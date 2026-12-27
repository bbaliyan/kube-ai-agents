package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestFreshActorsAndPinnedProviders(t *testing.T) {
	var cloud, local atomic.Int32
	remote := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { cloud.Add(1); w.WriteHeader(500) }))
	defer remote.Close()
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		local.Add(1)
		var req struct {
			Model    string
			Messages []message
		}
		if json.NewDecoder(r.Body).Decode(&req) != nil || req.Model != "private" || len(req.Messages) != 2 || r.Header.Get("Authorization") != "Bearer local-key" {
			t.Error("wrong model, key or conversation")
			w.WriteHeader(400)
			return
		}
		var p prompt
		if json.Unmarshal([]byte(req.Messages[1].Content), &p) != nil || !strings.Contains(req.Messages[0].Content, p.Role+" review") || string(p.Snapshot) != fmt.Sprintf(`{"intent":"%s"}`, p.Binding) {
			t.Error("context crossed reviews")
		}
		switch p.Binding {
		case "redirect":
			http.Redirect(w, r, remote.URL, 307)
		case "duplicate":
			io.WriteString(w, `{"choices":[],"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"{}"}}]}`)
		case "down":
			w.WriteHeader(503)
		case "truncated":
			io.WriteString(w, `{"choices":[{"finish_reason":"length","message":{"role":"assistant","content":"{}"}}]}`)
		default:
			io.WriteString(w, `{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"{}"}}]}`)
		}
	}))
	defer provider.Close()
	t.Setenv("REVIEW_KEY_restricted", "local-key")
	policy := fmt.Sprintf(`{"routes":{"restricted":{"location":"local","model":"private","url":%q},"public":{"location":"cloud","model":"public","url":%q}}}`, provider.URL, remote.URL)
	gatewayHandler := gateway(policy, "key")
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(policy)))[:16]
	send := func(project, role, class, revision string, expiry int64) int {
		proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("Authorization") != "Bearer placeholder" {
				t.Error("actor credential")
			}
			r.Header.Set("Authorization", "Bearer key")
			r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/shop/r-%d-%s-%s-aaaaaaaaaaaaaaaaaaaa", expiry, class, revision))
			gatewayHandler(w, r)
		}))
		defer proxy.Close()
		h := actor(proxy.URL)
		data := fmt.Sprintf(`{"binding":%q,"role":%q,"snapshot":{"intent":%q}}`, project, role, project)
		call := func() int {
			w := httptest.NewRecorder()
			h(w, httptest.NewRequest("POST", "/review", strings.NewReader(data)))
			return w.Code
		}
		code := call()
		if call() != 403 {
			t.Error("actor reused")
		}
		return code
	}
	soon := time.Now().Unix() + 60
	for _, project := range []string{"one", "two"} {
		for _, role := range []string{"code", "security", "privacy"} {
			if send(project, role, "restricted", hash, soon) != 200 {
				t.Fatal("review failed")
			}
		}
	}
	for _, failure := range []string{"down", "redirect", "truncated", "duplicate"} {
		if send(failure, "code", "restricted", hash, soon) != 502 {
			t.Fatal(failure)
		}
	}
	if send("one", "other", "public", hash, soon) != 400 || send("one", "code", "internal", hash, soon) != 502 || send("one", "code", "unknown", hash, soon) != 502 || send("one", "code", "public", strings.Repeat("0", 16), soon) != 502 || send("one", "code", "public", hash, soon-120) != 502 {
		t.Fatal("invalid request accepted")
	}
	if local.Load() != 10 || cloud.Load() != 0 {
		t.Fatal("unexpected provider call")
	}
}

func TestRoleInstructions(t *testing.T) {
	for role, marker := range map[string]string{"code": "criteria", "security": "least_privilege", "privacy": "retention"} {
		t.Run(role, func(t *testing.T) {
			proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var messages []message
				if json.NewDecoder(r.Body).Decode(&messages) != nil || len(messages) != 2 {
					t.Error("expected exactly two messages")
					return
				}
				if messages[0].Role != "system" || !strings.Contains(messages[0].Content, marker) ||
					strings.Contains(messages[0].Content, "synthetic-seed") ||
					messages[1].Role != "user" || !strings.Contains(messages[1].Content, "synthetic-seed") {
					t.Error("role or snapshot in wrong message")
				}
				io.WriteString(w, "{}")
			}))
			defer proxy.Close()
			for _, match := range []bool{true, false} {
				selected, expected := role, 200
				if !match {
					selected, expected = "mismatch", 400
				}
				body := fmt.Sprintf(`{"binding":"nonce","role":%q,"snapshot":{"intent":"synthetic-seed","assessment":{"role":%q}}}`, role, selected)
				w := httptest.NewRecorder()
				actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", strings.NewReader(body)))
				if w.Code != expected {
					t.Errorf("got %d, expected %d", w.Code, expected)
				}
			}
		})
	}
}
