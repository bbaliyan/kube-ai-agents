package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
)

// openCode is the part of the OpenCode v2 API that the controller calls. The paths and shapes follow
// /openapi.json of the OpenCode release in the opencode-agent image (2.4.5). Every answer is wrapped
// in {"data": ...}.
type openCode interface {
	// Active returns the IDs of the OpenCode sessions that run a turn.
	Active(ctx context.Context, actor string) (map[string]bool, error)
	Permissions(ctx context.Context, actor string) ([]Permission, error)
	Sessions(ctx context.Context, actor string, limit int) ([]OCSession, error)
	Messages(ctx context.Context, actor, sessionID string, limit int) ([]Line, error)
	CreateSession(ctx context.Context, actor, title, agent string) (string, error)
	Prompt(ctx context.Context, actor, sessionID, messageID, text string) error
	ReplyPermission(ctx context.Context, actor, sessionID, permissionID, decision string) error
}

type Permission struct {
	ID        string `json:"id"`
	SessionID string `json:"sessionID"`
	Action    string `json:"action"`
	Message   string `json:"message,omitempty"`
}

type OCSession struct {
	ID    string `json:"id"`
	Title string `json:"title"`
}

// Line is one message of a saved transcript.
type Line struct {
	Role string `json:"role"`
	Text string `json:"text"`
}

// routerClient reaches the actors through atenet-router. The router picks the actor from the header
// ate-target-actor, and it admits the controller by the SPIFFE ID in its pod certificate.
type routerClient struct {
	base     *url.URL
	atespace string
	password func() (string, error)
	http     *http.Client
}

func newRouterTransport(routerHost, certFile, caFile string) *http.Transport {
	return &http.Transport{
		DialTLSContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			bundle, err := os.ReadFile(certFile)
			if err != nil {
				return nil, err
			}
			cert, err := tls.X509KeyPair(bundle, bundle)
			if err != nil {
				return nil, fmt.Errorf("pod certificate: %w", err)
			}
			pool, err := certPool(caFile)
			if err != nil {
				return nil, err
			}
			d := tls.Dialer{Config: &tls.Config{
				MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{cert},
				RootCAs: pool, ServerName: routerHost, NextProtos: []string{"http/1.1"},
			}}
			return d.DialContext(ctx, network, addr)
		},
		MaxIdleConnsPerHost:   64,
		IdleConnTimeout:       90 * time.Second,
		ResponseHeaderTimeout: 0, // the event stream of OpenCode stays open
	}
}

// target sets what every request to an actor needs: the router address, the actor header and the
// basic auth of OpenCode. The UI of OpenCode is open, so the proxy must never rely on it for access.
func (c *routerClient) target(r *http.Request, actor string) error {
	pw, err := c.password()
	if err != nil {
		return err
	}
	r.URL.Scheme, r.URL.Host, r.Host = c.base.Scheme, c.base.Host, c.base.Hostname()
	r.Header.Set("ate-target-actor", c.atespace+"/"+actor)
	r.SetBasicAuth("opencode", pw)
	return nil
}

func (c *routerClient) call(ctx context.Context, actor, method, path string, body, out any) error {
	var reader io.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return err
		}
		reader = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, path, reader)
	if err != nil {
		return err
	}
	if err := c.target(req, actor); err != nil {
		return err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		msg, _ := io.ReadAll(io.LimitReader(resp.Body, 512))
		return fmt.Errorf("%s %s: %s: %s", method, path, resp.Status, strings.TrimSpace(string(msg)))
	}
	if out == nil {
		return nil
	}
	return json.NewDecoder(resp.Body).Decode(out)
}

func (c *routerClient) Active(ctx context.Context, actor string) (map[string]bool, error) {
	var out struct {
		Data map[string]json.RawMessage `json:"data"`
	}
	if err := c.call(ctx, actor, http.MethodGet, "/api/session/active", nil, &out); err != nil {
		return nil, err
	}
	active := map[string]bool{}
	for id := range out.Data {
		active[id] = true
	}
	return active, nil
}

func (c *routerClient) Permissions(ctx context.Context, actor string) ([]Permission, error) {
	var out struct {
		Data []Permission `json:"data"`
	}
	return out.Data, c.call(ctx, actor, http.MethodGet, "/api/permission/request", nil, &out)
}

func (c *routerClient) Sessions(ctx context.Context, actor string, limit int) ([]OCSession, error) {
	var out struct {
		Data []OCSession `json:"data"`
	}
	path := fmt.Sprintf("/api/session?order=desc&limit=%d", limit)
	return out.Data, c.call(ctx, actor, http.MethodGet, path, nil, &out)
}

func (c *routerClient) Messages(ctx context.Context, actor, sessionID string, limit int) ([]Line, error) {
	var out struct {
		Data []struct {
			Type    string `json:"type"`
			Text    string `json:"text"`
			Content []struct {
				Type string `json:"type"`
				Text string `json:"text"`
				Name string `json:"name"`
			} `json:"content"`
		} `json:"data"`
	}
	path := fmt.Sprintf("/api/session/%s/message?order=desc&limit=%d", url.PathEscape(sessionID), limit)
	if err := c.call(ctx, actor, http.MethodGet, path, nil, &out); err != nil {
		return nil, err
	}
	var lines []Line
	for i := len(out.Data) - 1; i >= 0; i-- { // oldest first
		m := out.Data[i]
		switch m.Type {
		case "user":
			lines = append(lines, Line{Role: "user", Text: m.Text})
		case "assistant":
			var parts []string
			for _, c := range m.Content {
				switch c.Type {
				case "text":
					parts = append(parts, c.Text)
				case "tool":
					parts = append(parts, "[tool "+c.Name+"]")
				}
			}
			if len(parts) > 0 {
				lines = append(lines, Line{Role: "assistant", Text: strings.Join(parts, "\n")})
			}
		}
	}
	return lines, nil
}

func (c *routerClient) CreateSession(ctx context.Context, actor, title, agent string) (string, error) {
	var out struct {
		Data OCSession `json:"data"`
	}
	err := c.call(ctx, actor, http.MethodPost, "/api/session", map[string]string{"title": title, "agent": agent}, &out)
	return out.Data.ID, err
}

func (c *routerClient) Prompt(ctx context.Context, actor, sessionID, messageID, text string) error {
	path := fmt.Sprintf("/api/session/%s/prompt", url.PathEscape(sessionID))
	return c.call(ctx, actor, http.MethodPost, path, map[string]string{"id": messageID, "text": text}, nil)
}

func (c *routerClient) ReplyPermission(ctx context.Context, actor, sessionID, permissionID, decision string) error {
	path := fmt.Sprintf("/api/session/%s/permission/%s/reply", url.PathEscape(sessionID), url.PathEscape(permissionID))
	return c.call(ctx, actor, http.MethodPost, path, map[string]string{"decision": decision}, nil)
}
