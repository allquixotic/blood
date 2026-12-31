// Independent test-only QUIC and WebTransport implementation. Built from
// the pinned Go module beside the draft-16 fixtures with CGO disabled.
package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/binary"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"time"

	"github.com/quic-go/quic-go"
	"github.com/quic-go/quic-go/http3"
	wt "github.com/quic-go/webtransport-go"
)

const pages = 640

func page(n int) []byte {
	b := bytes.Repeat([]byte{byte(n % 251)}, 1024)
	binary.BigEndian.PutUint16(b, uint16(n))
	return b
}

func exchange(ctx context.Context, sess *wt.Session, server bool) error {
	for i := 1; i <= pages; i++ {
		b := page(i)
		// Alternate requests and responses to bound the number of live
		// streams independently from the total stream count.
		for _, write := range []bool{!server, server} {
			if write {
				out, err := sess.OpenUniStreamSync(ctx)
				if err != nil {
					return fmt.Errorf("open page %d: %w", i, err)
				}
				if _, err := out.Write(b); err != nil {
					return err
				}
				if err := out.Close(); err != nil {
					return err
				}
			} else {
				in, err := sess.AcceptUniStream(ctx)
				if err != nil {
					return fmt.Errorf("accept page %d: %w", i, err)
				}
				data, err := io.ReadAll(io.LimitReader(in, 1025))
				if err != nil {
					return err
				}
				if !bytes.Equal(data, b) {
					return fmt.Errorf("unexpected page %d of length %d", i, len(data))
				}
			}
		}
	}
	if server {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-sess.Context().Done():
			return nil
		}
	}
	if err := sess.CloseWithError(0, "done"); err != nil {
		return err
	}
	// Allow the final WebTransport capsule to leave before closing QUIC.
	time.Sleep(150 * time.Millisecond)
	return nil
}

func run(ctx context.Context, server bool, port, pki string) error {
	addr := net.JoinHostPort("127.0.0.1", port)
	settings := &wt.Config{MaxIncomingStreams: 16, MaxIncomingUniStreams: 16, MaxIncomingData: 262144}
	qc := &quic.Config{EnableDatagrams: true, EnableStreamResetPartialDelivery: true, DisablePathMTUDiscovery: true, MaxIncomingUniStreams: 48}
	if server {
		id, err := tls.LoadX509KeyPair(filepath.Join(pki, "leaf.crt"), filepath.Join(pki, "leaf.key"))
		if err != nil {
			return err
		}
		socket, err := net.ListenPacket("udp4", addr)
		if err != nil {
			return err
		}
		defer socket.Close()
		h3 := &http3.Server{
			TLSConfig:  http3.ConfigureTLSConfig(&tls.Config{Certificates: []tls.Certificate{id}, MinVersion: tls.VersionTLS13}),
			QUICConfig: qc,
		}
		peer := &wt.Server{H3: h3, Config: settings}
		defer peer.Close()
		done := make(chan error, 2)
		h3.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/game" {
				http.NotFound(w, r)
				return
			}
			s, err := peer.Upgrade(w, r)
			if err != nil {
				done <- err
				return
			}
			done <- exchange(ctx, s, true)
		})
		go func() { done <- peer.Serve(socket) }()
		fmt.Println("ready")
		select {
		case <-ctx.Done():
			return ctx.Err()
		case err := <-done:
			return err
		}
	}
	cert, err := os.ReadFile(filepath.Join(pki, "ca.crt"))
	if err != nil {
		return err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(cert) {
		return fmt.Errorf("invalid fixture CA")
	}
	cfg := &tls.Config{ServerName: "localhost", RootCAs: roots, MinVersion: tls.VersionTLS13, NextProtos: []string{http3.NextProtoH3}}
	qc.RequireStreamCreditRelease = true
	conn, err := quic.DialAddr(ctx, addr, cfg, qc)
	if err != nil {
		return err
	}
	defer conn.CloseWithError(quic.ApplicationErrorCode(http3.ErrCodeNoError), "")
	w := &wt.Transport{Config: settings}
	defer w.Close()
	client, err := w.NewClientConn(conn)
	if err != nil {
		return err
	}
	authority := os.Getenv("UL_NATIVE_AUTHORITY")
	if authority == "" {
		authority = "localhost:" + port
	}
	_, session, err := client.Dial(ctx, "https://"+authority+"/game", nil)
	if err != nil {
		return err
	}
	return exchange(ctx, session, false)
}

func main() {
	if len(os.Args) != 4 || (os.Args[1] != "client" && os.Args[1] != "server") {
		log.Fatal("expected role, port and fixture PKI directory")
	}
	port, err := strconv.Atoi(os.Args[2])
	if err != nil || port <= 0 || port > 65535 {
		log.Fatal("invalid port")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	if err := run(ctx, os.Args[1] == "server", os.Args[2], os.Args[3]); err != nil {
		log.Fatal(err)
	}
	fmt.Printf("passed sent=%d received=%d\n", pages, pages)
}
