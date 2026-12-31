// Independent localhost-only peer for the WebTransport draft-16 wire profile.
// Built with CGO_ENABLED=0. The default build verifies the stock webtransport-go release.
package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"time"

	"github.com/quic-go/quic-go"
	"github.com/quic-go/quic-go/http3"
	wt "github.com/quic-go/webtransport-go"
)

var (
	cert    = flag.String("cert", "", "test TLS certificate")
	key     = flag.String("key", "", "test TLS private key")
	ca      = flag.String("ca", "", "test CA")
	port    = flag.Int("port", 0, "loopback port")
	bulk    = flag.Bool("bulk", false, "include unidirectional bulk stream")
	edge    = flag.Bool("edge", false, "test partial reset and maximum application datagram")
	timeout = flag.Duration("timeout", 30*time.Second, "test timeout")
	limits  = &wt.Config{MaxIncomingStreams: 16, MaxIncomingUniStreams: 16, MaxIncomingData: 262144}
)

func stream(ctx context.Context, s *wt.Session, server, uni bool) error {
	data := []byte("attack")
	if uni {
		data = []byte("room-state")
	}
	var in io.Reader
	var out io.WriteCloser
	var err error
	if uni {
		if server {
			in, err = s.AcceptUniStream(ctx)
		} else {
			out, err = s.OpenUniStreamSync(ctx)
		}
	} else {
		var bidi *wt.Stream
		if server {
			bidi, err = s.AcceptStream(ctx)
		} else {
			bidi, err = s.OpenStreamSync(ctx)
		}
		in, out = bidi, bidi
	}
	if err != nil {
		return err
	}
	if server {
		data, err = io.ReadAll(io.LimitReader(in, 1<<20))
		if err != nil {
			return err
		}
		if uni {
			if out, err = s.OpenUniStreamSync(ctx); err != nil {
				return err
			}
		}
	}
	if _, err = out.Write(data); err != nil {
		return err
	}
	if err = out.Close(); err != nil {
		return err
	}
	if !server {
		if uni {
			in, err = s.AcceptUniStream(ctx)
			if err != nil {
				return err
			}
		}
		received, err := io.ReadAll(io.LimitReader(in, 1<<20))
		if err != nil {
			return err
		}
		if !bytes.Equal(received, data) {
			return fmt.Errorf("unexpected echo %x", received)
		}
	}
	return nil
}

func datagram(ctx context.Context, s *wt.Session, server bool, payload []byte) error {
	for {
		if server {
			b, err := s.ReceiveDatagram(ctx)
			if err != nil {
				return err
			}
			if err := s.SendDatagram(b); err != nil {
				return err
			}
			return nil
		}
		if err := s.SendDatagram(payload); err != nil {
			return err
		}
		trial, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
		b, err := s.ReceiveDatagram(trial)
		cancel()
		if errors.Is(err, context.DeadlineExceeded) && ctx.Err() == nil {
			continue
		}
		if err != nil {
			return err
		}
		if !bytes.Equal(b, payload) {
			return fmt.Errorf("unexpected echo %x", b)
		}
		return nil
	}
}

func receiveReset(ctx context.Context, s *wt.Session) error {
	in, err := s.AcceptUniStream(ctx)
	if err != nil {
		return err
	}
	prefix, err := io.ReadAll(io.LimitReader(in, 32))
	var reset *wt.StreamError
	if !errors.As(err, &reset) || !reset.Remote || reset.ErrorCode != 77 || string(prefix) != "keep" {
		return fmt.Errorf("expected reliable prefix and remote reset 77, got %q %v", prefix, err)
	}
	return nil
}

// Run this after bulk so AcceptUniStream cannot race two application readers.
func resetAndProbe(ctx context.Context, s *wt.Session, server bool) error {
	maxPayload := bytes.Repeat([]byte{'z'}, 1149)
	if server {
		reset := make(chan error, 1)
		go func() { reset <- receiveReset(ctx, s) }()
		for {
			b, err := s.ReceiveDatagram(ctx)
			if err != nil {
				return err
			}
			if bytes.Equal(b, maxPayload) {
				// Delay the final echo until the independent reset check passes.
				if err := <-reset; err != nil {
					return err
				}
				return s.SendDatagram(b)
			}
			// A lost echo can cause another position update during this phase.
			if err := s.SendDatagram(b); err != nil {
				return err
			}
		}
	}
	out, err := s.OpenUniStreamSync(ctx)
	if err != nil {
		return err
	}
	// The implementation reliably delivers the stream prefix before reset.
	out.CancelWrite(77)
	return datagram(ctx, s, false, maxPayload)
}

func exchange(ctx context.Context, s *wt.Session, server bool) error {
	results := make(chan error, 3)
	go func() { results <- stream(ctx, s, server, false) }()
	go func() { results <- datagram(ctx, s, server, []byte("pos")) }()
	count := 2
	if *bulk {
		count++
		go func() { results <- stream(ctx, s, server, true) }()
	}
	for range count {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case err := <-results:
			if err != nil {
				return err
			}
		}
	}
	if *edge {
		if err := resetAndProbe(ctx, s, server); err != nil {
			return err
		}
	}
	if server {
		// Keep replying to retransmitted application datagrams until the client closes.
		for {
			packet, err := s.ReceiveDatagram(ctx)
			if err != nil {
				if ctx.Err() != nil {
					return ctx.Err()
				}
				return nil
			}
			if err := s.SendDatagram(packet); err != nil {
				return err
			}
		}
	}
	return s.CloseWithError(0, "done")
}

func runServer(ctx context.Context, addr string) error {
	identity, err := tls.LoadX509KeyPair(*cert, *key)
	if err != nil {
		return err
	}
	udp, err := net.ListenPacket("udp4", addr)
	if err != nil {
		return err
	}
	defer udp.Close()
	h := &http3.Server{TLSConfig: http3.ConfigureTLSConfig(&tls.Config{Certificates: []tls.Certificate{identity}, MinVersion: tls.VersionTLS13}),
		QUICConfig: &quic.Config{EnableDatagrams: true, EnableStreamResetPartialDelivery: true, DisablePathMTUDiscovery: true}}
	server := &wt.Server{H3: h, Config: limits}
	defer server.Close()
	done := make(chan error, 2)
	h.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/game" {
			http.NotFound(w, r)
			return
		}
		session, err := server.Upgrade(w, r)
		if err != nil {
			done <- err
			return
		}
		done <- exchange(ctx, session, true)
	})
	go func() { done <- server.Serve(udp) }()
	fmt.Printf("READY h3 localhost:%d\n", *port)
	select {
	case <-ctx.Done():
		return ctx.Err()
	case err := <-done:
		return err
	}
}

func runClient(ctx context.Context, addr string) error {
	trust := x509.NewCertPool()
	certificate, err := os.ReadFile(*ca)
	if err != nil {
		return err
	}
	if !trust.AppendCertsFromPEM(certificate) {
		return errors.New("invalid test CA")
	}
	tc := &tls.Config{ServerName: "localhost", RootCAs: trust, MinVersion: tls.VersionTLS13, NextProtos: []string{http3.NextProtoH3}}
	qc := &quic.Config{EnableDatagrams: true, EnableStreamResetPartialDelivery: true, RequireStreamCreditRelease: true, DisablePathMTUDiscovery: true}
	conn, err := quic.DialAddr(ctx, addr, tc, qc)
	if err != nil {
		return err
	}
	defer conn.CloseWithError(quic.ApplicationErrorCode(http3.ErrCodeNoError), "")
	t := &wt.Transport{Config: limits}
	defer t.Close()
	client, err := t.NewClientConn(conn)
	if err != nil {
		return err
	}
	authority := *port
	_, sess, err := client.Dial(ctx, fmt.Sprintf("https://localhost:%d/game", authority), nil)
	if err != nil {
		return err
	}
	if err := exchange(ctx, sess, false); err != nil {
		return err
	}
	// Don't race WT_CLOSE_SESSION with an immediate CONNECTION_CLOSE.
	select {
	case <-conn.Context().Done():
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(500 * time.Millisecond):
	}
	return nil
}

func main() {
	flag.Parse()
	if *port <= 0 || *port > 65535 {
		log.Fatal("loopback -port required")
	}
	ctx, cancel := context.WithTimeout(context.Background(), *timeout)
	defer cancel()
	addr := net.JoinHostPort("127.0.0.1", strconv.Itoa(*port))
	var err error
	switch flag.Arg(0) {
	case "server":
		err = runServer(ctx, addr)
	case "client":
		err = runClient(ctx, addr)
	default:
		log.Fatal("expected server or client")
	}
	if err != nil {
		log.Fatal(err)
	}
	fmt.Printf("PASS independent HTTP/3 %s\n", flag.Arg(0))
}
