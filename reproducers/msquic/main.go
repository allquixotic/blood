package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"log"
	"net"
	"os"
	"strconv"
	"time"

	"github.com/quic-go/quic-go"
	"github.com/quic-go/quic-go/qlog"
	"github.com/quic-go/quic-go/qlogwriter"
)

// Drop just the selected outgoing datagram, preserving all other bytes.
type datagrams interface {
	net.PacketConn
	SetReadBuffer(int) error
	SetWriteBuffer(int) error
}

type loss struct {
	datagrams
	drop int
}

func (c *loss) WriteTo(b []byte, a net.Addr) (int, error) {
	c.drop--
	if c.drop == 0 {
		fmt.Printf("drop client UDP len=%d\n", len(b))
		return len(b), nil
	}
	return c.datagrams.WriteTo(b, a)
}

// Only record public headers, sizes, ACK and CRYPTO offsets from this client.
type trace struct{}

func (trace) AddProducer() qlogwriter.Recorder { return trace{} }
func (trace) Close() error                     { return nil }
func (trace) RecordEvent(event qlogwriter.Event) {
	switch e := event.(type) {
	case qlog.PacketSent:
		packet("client", e.Header, e.Frames)
	case qlog.PacketReceived:
		packet("server", e.Header, e.Frames)
	case qlog.PacketDropped:
		if e.Trigger == qlog.PacketDropUnexpectedSourceConnectionID {
			fmt.Printf("ignored server %s SCID=%s DCID=%s reason=%s\n", e.Header.PacketType, e.Header.SrcConnectionID, e.Header.DestConnectionID, e.Trigger)
		}
	}
}

func packet(from string, h qlog.PacketHeader, frames []qlog.Frame) {
	if h.PacketType != qlog.PacketTypeInitial && h.PacketType != qlog.PacketTypeRetry {
		return
	}
	details := ""
	for _, f := range frames {
		switch x := f.Frame.(type) {
		case *qlog.CryptoFrame:
			details += fmt.Sprintf(" CRYPTO offset=%d len=%d", x.Offset, x.Length)
		case *qlog.AckFrame:
			details += fmt.Sprintf(" ACK %v", x.AckRanges)
		}
	}
	fmt.Printf("%s %s PN=%d SCID=%s DCID=%s%s\n", from, h.PacketType, h.PacketNumber, h.SrcConnectionID, h.DestConnectionID, details)
}

func main() {
	if len(os.Args) != 4 {
		log.Fatal("usage: client PORT CA_FILE DROP_NUMBER (0 for no loss)")
	}
	port, err := strconv.ParseUint(os.Args[1], 10, 16)
	if err != nil || port == 0 {
		log.Fatal("invalid port")
	}
	root, err := os.ReadFile(os.Args[2])
	ca := x509.NewCertPool()
	if err != nil || !ca.AppendCertsFromPEM(root) {
		log.Fatal("invalid CA")
	}
	n, err := strconv.Atoi(os.Args[3])
	if err != nil || n < 0 || n > 2 {
		log.Fatal("invalid drop")
	}
	udp, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		log.Fatal(err)
	}
	defer udp.Close()
	cfg := &quic.Config{
		Versions: []quic.Version{quic.Version1}, HandshakeIdleTimeout: 2 * time.Second,
		Tracer: func(context.Context, bool, quic.ConnectionID) qlogwriter.Trace { return trace{} },
	}
	tc := &tls.Config{RootCAs: ca, ServerName: "localhost", NextProtos: []string{"interop"}}
	addr := &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: int(port)}
	conn, err := quic.Dial(context.Background(), &loss{udp, n}, addr, tc, cfg)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println("connected")
	conn.CloseWithError(0, "")
}
