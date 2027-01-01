"""Test isolated, headless engines against a synthetic local WebTransport echo server."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "build/browser"
PKI = BASE / "pki"
HERE = Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


MODES = ("direct", "retry", "loss", "retry-loss", "reject")


class Loopback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=UTF-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(self.server.page)

    def do_POST(self):
        if self.path != "/report":
            self.send_error(404)
            return
        self.server.result = json.loads(self.rfile.read(min(int(self.headers['Content-Length']), 4096)))
        self.send_response(204)
        self.end_headers()


def run(engine, mode, browser, streams):
    der = ssl.PEM_cert_to_DER_cert((PKI / 'leaf.crt').read_text())
    sha = list(hashlib.sha256(der).digest())
    html = (HERE / 'client.html').read_text().replace("CERT_HASH", json.dumps(sha))
    # Give sustained transfers up to 100 ms per stream, capped by the
    # 640-stream limit. The page also enforces an independent stall timer.
    seconds = max(11, (streams + 9) // 10) if mode != "reject" else 11
    html = html.replace("STREAM_COUNT", str(streams)).replace("TOTAL_MS", str(seconds * 1000))
    with ThreadingHTTPServer(("127.0.0.1", 0), Loopback) as http:
        page = browser.new_page()
        http.page, http.result, http.timeout = html.encode(), None, .3
        port = http.server_port
        origin = f"http://127.0.0.1:{port}"
        allowed = "https://example.invalid" if mode == 'reject' else origin
        server = subprocess.Popen([BASE / 'server', str(port), PKI, mode, allowed, str(seconds)],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        worker = None
        try:
            if server.stdout.readline().strip() != 'ready':
                raise RuntimeError("listener startup failed")
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            page.goto(origin, wait_until="commit", timeout=20000)
            end = time.monotonic() + seconds + 6
            while not http.result and time.monotonic() < end:
                time.sleep(.03)
            try:
                log = server.communicate(timeout=2)[0]
            except subprocess.TimeoutExpired:
                server.kill()
                log = server.communicate()[0]
            print(engine, browser.version, mode, http.result, log.strip(), flush=True)
            if mode == "reject":
                return bool(server.returncode == 0 and http.result and http.result.get("step") == "ready" and "error" in http.result
                            and "rejected status=403" in log and "connected draft=" not in log)
            return bool(server.returncode == 0 and http.result and http.result.get("ok")
                        and http.result.get("completed") == streams
                        and http.result.get("written") == http.result.get("echoed") == 3
                        and f"echo finished={streams+1} bytes={streams*16384+8192} datagrams=3" in log
                        and "close code=42" in log and (not mode.startswith("retry") or "retry" in log.splitlines())
                        and (mode != "loss" or log.count("dropped initial") == 1)
                        and (mode != "retry-loss" or log.count("dropped challenge") == 1))
        finally:
            if worker:
                http.shutdown()
            if server.poll() is None:
                server.kill()
                server.wait()
            page.close()


def launch(pw, engine):
    if engine == "chrome":
        return pw.chromium.launch(headless=True, executable_path=CHROME, args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost"])
    if engine == "firefox":
        return pw.firefox.launch(headless=True)
    return pw.webkit.launch(headless=True, proxy={"server":"http://127.0.0.1:1","bypass":"127.0.0.1,localhost"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=["chrome", "firefox", "webkit"])
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--streams", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.streams <= 640:
        parser.error("--streams must be in 1..640")
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    from playwright.sync_api import sync_playwright
    ok = True
    with sync_playwright() as pw:
        for engine in [args.engine] if args.engine else ["chrome", "firefox", "webkit"]:
            browser = launch(pw, engine)
            try:
                for _ in range(args.repeat):
                    for mode in [args.mode] if args.mode else MODES:
                        if not run(engine, mode, browser, args.streams):
                            ok = False
            finally:
                browser.close()
    raise SystemExit(0 if ok else 1)
