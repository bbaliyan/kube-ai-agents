// Command session-gate is a reverse proxy in front of atenet-router. While an actor is
// suspended, it answers the background requests of an open browser tab itself, so the
// tab does not wake the actor. Every other request goes to the router, which wakes it.
// "session-gate task" is the gate of the agent type task, see task.go.
package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"flag"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
)

func main() {
	if len(os.Args) > 1 && os.Args[1] == "task" {
		taskMain(os.Args[2:])
		return
	}
	listen := flag.String("listen", ":8080", "address to serve on")
	router := flag.String("router", "atenet-router.ate-system.svc:443", "address of atenet-router")
	routerCert := flag.String("router-cert", "/var/run/router/credential-bundle.pem", "pod certificate and key for the router")
	routerCA := flag.String("router-ca", "/var/run/router/ca.pem", "CA of the router")
	api := flag.String("api", "api.ate-system.svc:443", "address of ate-api-server")
	apiToken := flag.String("api-token", "/var/run/ate-api/token", "service account token for ate-api-server")
	apiCA := flag.String("api-ca", "/var/run/ate-api/ca.pem", "CA of ate-api-server")
	held := flag.String("held", "GET /api/event,GET /api/info,GET /api/experimental/automation,GET /api/config,GET /api/session/active,GET /api/session", "comma-separated requests that a suspended actor does not get")
	ttl := flag.Duration("cache", 5*time.Second, "how long a suspended state is cached")
	flag.Parse()

	ate, err := dialAPI(*api, *apiToken, *apiCA)
	if err != nil {
		slog.Error("ate api", "err", err)
		os.Exit(1)
	}
	g := newGate(routerProxy(*router, *routerCert, *routerCA), ate, strings.Split(*held, ","), *ttl)
	slog.Info("serving", "listen", *listen, "router", *router, "held", *held)
	srv := &http.Server{Addr: *listen, Handler: g, ReadHeaderTimeout: 10 * time.Second}
	if err := srv.ListenAndServe(); err != nil {
		slog.Error("serve", "err", err)
		os.Exit(1)
	}
}

// routerTransport connects to the router over mTLS. The files are read on each handshake,
// so a rotated pod certificate is used without a restart.
func routerTransport(addr, certFile, caFile string) *http.Transport {
	host, _, _ := net.SplitHostPort(addr)
	return &http.Transport{
		DialTLSContext: func(ctx context.Context, network, address string) (net.Conn, error) {
			cfg, err := tlsConfig(host, caFile)
			if err != nil {
				return nil, err
			}
			pem, err := os.ReadFile(certFile)
			if err != nil {
				return nil, err
			}
			cert, err := tls.X509KeyPair(pem, pem)
			if err != nil {
				return nil, err
			}
			cfg.Certificates = []tls.Certificate{cert}
			return (&tls.Dialer{Config: cfg}).DialContext(ctx, network, address)
		},
		IdleConnTimeout: 90 * time.Second,
	}
}

func routerProxy(addr, certFile, caFile string) http.Handler {
	target := &url.URL{Scheme: "https", Host: addr}
	return &httputil.ReverseProxy{
		Transport: routerTransport(addr, certFile, caFile),
		Rewrite: func(r *httputil.ProxyRequest) {
			r.SetURL(target)
			// Rewrite drops X-Forwarded-*; keep what the ingress recorded about the client.
			r.Out.Header["X-Forwarded-For"] = r.In.Header["X-Forwarded-For"]
			r.SetXForwarded()
			if proto := r.In.Header.Get("X-Forwarded-Proto"); proto != "" {
				r.Out.Header.Set("X-Forwarded-Proto", proto)
			}
			r.Out.Host = r.In.Host
			// The login cookie is valid on the host of every user, so the actor must not read or set one.
			r.Out.Header.Del("Cookie")
		},
		ModifyResponse: func(r *http.Response) error {
			r.Header.Del("Set-Cookie")
			return nil
		},
	}
}

func tlsConfig(serverName, caFile string) (*tls.Config, error) {
	pem, err := os.ReadFile(caFile)
	if err != nil {
		return nil, err
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return nil, fmt.Errorf("%s holds no certificate", caFile)
	}
	return &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: pool, ServerName: serverName}, nil
}

// dialAPI connects to ate-api-server with a service account token whose audience is the API Service.
func dialAPI(addr, tokenFile, caFile string) (ateapi.ControlClient, error) {
	host, _, _ := net.SplitHostPort(addr)
	conn, err := grpc.NewClient("dns:///"+addr,
		grpc.WithTransportCredentials(&rotatingTLS{serverName: host, caFile: caFile}),
		grpc.WithPerRPCCredentials(bearerFile(tokenFile)))
	if err != nil {
		return nil, err
	}
	return ateapi.NewControlClient(conn), nil
}

type bearerFile string

func (f bearerFile) GetRequestMetadata(context.Context, ...string) (map[string]string, error) {
	b, err := os.ReadFile(string(f))
	if err != nil {
		return nil, err
	}
	return map[string]string{"authorization": "Bearer " + strings.TrimSpace(string(b))}, nil
}

func (bearerFile) RequireTransportSecurity() bool { return true }

// rotatingTLS reads the CA on each handshake. gRPC's own TLS credentials read it once; its
// security/advancedtls module can reload it, but is a second module for these few lines.
type rotatingTLS struct{ serverName, caFile string }

func (r *rotatingTLS) ClientHandshake(ctx context.Context, authority string, conn net.Conn) (net.Conn, credentials.AuthInfo, error) {
	cfg, err := tlsConfig(r.serverName, r.caFile)
	if err != nil {
		return nil, nil, err
	}
	return credentials.NewTLS(cfg).ClientHandshake(ctx, authority, conn)
}

func (r *rotatingTLS) ServerHandshake(net.Conn) (net.Conn, credentials.AuthInfo, error) {
	return nil, nil, fmt.Errorf("client only")
}

func (r *rotatingTLS) Info() credentials.ProtocolInfo {
	return credentials.ProtocolInfo{SecurityProtocol: "tls"}
}

func (r *rotatingTLS) Clone() credentials.TransportCredentials { c := *r; return &c }

func (r *rotatingTLS) OverrideServerName(string) error { return nil }
