package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"net"
	"os"
	"strings"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
)

// ateAPI is the part of the Agent Substrate control API that the controller calls.
// ateapi.ControlClient satisfies it, and the tests use a fake.
type ateAPI interface {
	ListActors(ctx context.Context, in *ateapi.ListActorsRequest, opts ...grpc.CallOption) (*ateapi.ListActorsResponse, error)
	CreateActor(ctx context.Context, in *ateapi.CreateActorRequest, opts ...grpc.CallOption) (*ateapi.Actor, error)
	ResumeActor(ctx context.Context, in *ateapi.ResumeActorRequest, opts ...grpc.CallOption) (*ateapi.ResumeActorResponse, error)
	SuspendActor(ctx context.Context, in *ateapi.SuspendActorRequest, opts ...grpc.CallOption) (*ateapi.SuspendActorResponse, error)
	RevertActor(ctx context.Context, in *ateapi.RevertActorRequest, opts ...grpc.CallOption) (*ateapi.RevertActorResponse, error)
	DeleteActor(ctx context.Context, in *ateapi.DeleteActorRequest, opts ...grpc.CallOption) (*ateapi.Actor, error)
	GetActorEgressPolicy(ctx context.Context, in *ateapi.GetActorEgressPolicyRequest, opts ...grpc.CallOption) (*ateapi.EgressPolicy, error)
	CreateActorEgressPolicy(ctx context.Context, in *ateapi.CreateActorEgressPolicyRequest, opts ...grpc.CallOption) (*ateapi.EgressPolicy, error)
	UpdateActorEgressPolicy(ctx context.Context, in *ateapi.UpdateActorEgressPolicyRequest, opts ...grpc.CallOption) (*ateapi.EgressPolicy, error)
}

// dialAte connects to ate-api-server as the demo claude-code-multiplex does, but with files that the
// pod mounts: a ServiceAccount token whose audience is the API Service, and the ClusterTrustBundle
// that signs its serving certificate. Both files rotate, so each is read again when it is used.
func dialAte(substrateNamespace, tokenFile, caFile string) (ateapi.ControlClient, error) {
	serverName := fmt.Sprintf("api.%s.svc", substrateNamespace)
	creds := &rotatingTLS{config: func() (*tls.Config, error) {
		pool, err := certPool(caFile)
		if err != nil {
			return nil, err
		}
		return &tls.Config{MinVersion: tls.VersionTLS13, RootCAs: pool, ServerName: serverName}, nil
	}}
	conn, err := grpc.NewClient("dns:///"+net.JoinHostPort(serverName, "443"),
		grpc.WithTransportCredentials(creds),
		grpc.WithPerRPCCredentials(tokenFileCreds(tokenFile)))
	if err != nil {
		return nil, err
	}
	return ateapi.NewControlClient(conn), nil
}

func certPool(file string) (*x509.CertPool, error) {
	pem, err := os.ReadFile(file)
	if err != nil {
		return nil, err
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return nil, fmt.Errorf("%s holds no certificate", file)
	}
	return pool, nil
}

type tokenFileCreds string

func (f tokenFileCreds) GetRequestMetadata(context.Context, ...string) (map[string]string, error) {
	b, err := os.ReadFile(string(f))
	if err != nil {
		return nil, err
	}
	return map[string]string{"authorization": "Bearer " + strings.TrimSpace(string(b))}, nil
}

func (tokenFileCreds) RequireTransportSecurity() bool { return true }

// rotatingTLS builds the TLS config again for each handshake.
type rotatingTLS struct {
	config func() (*tls.Config, error)
}

func (r *rotatingTLS) ClientHandshake(ctx context.Context, authority string, conn net.Conn) (net.Conn, credentials.AuthInfo, error) {
	cfg, err := r.config()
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

func (r *rotatingTLS) Clone() credentials.TransportCredentials { return &rotatingTLS{config: r.config} }

func (r *rotatingTLS) OverrideServerName(string) error { return nil }
