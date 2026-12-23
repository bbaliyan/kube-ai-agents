package main

import (
	"bufio"
	"crypto/x509"
	"encoding/pem"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// newTestProxy returns the address of a routerProxy in front of a TLS server that stands in for the router.
func newTestProxy(t *testing.T, router http.HandlerFunc) string {
	t.Helper()
	backend := httptest.NewTLSServer(router)
	t.Cleanup(backend.Close)
	cert := backend.TLS.Certificates[0]
	key, err := x509.MarshalPKCS8PrivateKey(cert.PrivateKey)
	if err != nil {
		t.Fatal(err)
	}
	certPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: cert.Certificate[0]})
	keyPEM := pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: key})
	bundle := filepath.Join(t.TempDir(), "bundle.pem")
	if err := os.WriteFile(bundle, append(certPEM, keyPEM...), 0o600); err != nil {
		t.Fatal(err)
	}
	proxy := httptest.NewServer(routerProxy(backend.Listener.Addr().String(), bundle, bundle))
	t.Cleanup(proxy.Close)
	return proxy.Listener.Addr().String()
}

func TestCookiesDoNotCrossTheGate(t *testing.T) {
	for name, header := range map[string]string{"page": "text/html", "event stream": "text/event-stream"} {
		t.Run(name, func(t *testing.T) {
			var got http.Header
			addr := newTestProxy(t, func(w http.ResponseWriter, r *http.Request) {
				got = r.Header.Clone()
				w.Header().Set("Content-Type", header)
				w.Header().Add("Set-Cookie", "_oauth2_proxy=planted; Domain=example.com")
				w.Header().Add("Set-Cookie", "second=1")
				fmt.Fprint(w, "ok")
			})
			req, _ := http.NewRequest("GET", "http://"+addr+"/", nil)
			req.Header.Add("Cookie", "_oauth2_proxy=secret")
			req.Header.Add("Cookie", "_oauth2_proxy_1=secret")
			req.Header.Set("Authorization", "Basic kept")
			res, err := http.DefaultClient.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer res.Body.Close()
			if c := got.Values("Cookie"); len(c) != 0 {
				t.Errorf("the actor got the cookies %q", c)
			}
			if got.Get("Authorization") != "Basic kept" {
				t.Errorf("Authorization = %q, want it kept", got.Get("Authorization"))
			}
			if c := res.Header.Values("Set-Cookie"); len(c) != 0 {
				t.Errorf("the browser got the cookies %q", c)
			}
		})
	}
}

func TestCookiesDoNotCrossTheGateOnAWebSocket(t *testing.T) {
	var got http.Header
	addr := newTestProxy(t, func(w http.ResponseWriter, r *http.Request) {
		got = r.Header.Clone()
		conn, rw, err := http.NewResponseController(w).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		defer conn.Close()
		rw.WriteString("HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSet-Cookie: planted=1\r\n\r\n")
		rw.Flush()
		line, _ := rw.ReadString('\n')
		rw.WriteString("echo " + line)
		rw.Flush()
	})
	conn, err := net.Dial("tcp", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprintf(conn, "GET /api/pty HTTP/1.1\r\nHost: %s\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nCookie: _oauth2_proxy=secret\r\n\r\n", addr)
	reader := bufio.NewReader(conn)
	res, err := http.ReadResponse(reader, nil)
	if err != nil {
		t.Fatal(err)
	}
	if res.StatusCode != http.StatusSwitchingProtocols {
		t.Fatalf("status = %d, want 101", res.StatusCode)
	}
	if c := got.Values("Cookie"); len(c) != 0 {
		t.Errorf("the actor got the cookies %q", c)
	}
	if c := res.Header.Values("Set-Cookie"); len(c) != 0 {
		t.Errorf("the browser got the cookies %q", c)
	}
	fmt.Fprint(conn, "hello\n")
	if line, _ := reader.ReadString('\n'); strings.TrimSpace(line) != "echo hello" {
		t.Errorf("the open connection answered %q", line)
	}
}
