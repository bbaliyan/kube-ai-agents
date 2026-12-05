package main

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

type webHarness struct {
	*harness
	web      *web
	upstream *httptest.Server
	seen     []*http.Request
}

func newWebHarness(t *testing.T, sessions ...*Session) *webHarness {
	h := &webHarness{harness: newHarness(t, sessions...)}
	h.upstream = httptest.NewServer(http.HandlerFunc(func(rw http.ResponseWriter, r *http.Request) {
		h.seen = append(h.seen, r.Clone(r.Context()))
		_, _ = rw.Write([]byte("opencode"))
	}))
	t.Cleanup(h.upstream.Close)
	base, _ := url.Parse(h.upstream.URL)
	rc := &routerClient{base: base, atespace: "sessions", password: func() (string, error) { return "pw", nil },
		http: &http.Client{Transport: http.DefaultTransport.(*http.Transport).Clone()}}
	h.web = newWeb(h.cfg, h.kube, rc, []byte("0123456789abcdef0123456789abcdef"))
	h.web.now = func() time.Time { return h.now }
	return h
}

// request sends a request to a host as a user. An empty user sends no login.
func (h *webHarness) request(method, host, path, user string, header map[string]string, body string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(method, "https://"+host+path, strings.NewReader(body))
	if user != "" {
		r.AddCookie(&http.Cookie{Name: authCookie, Value: h.web.sign(user, h.now.Add(time.Hour))})
	}
	r.AddCookie(&http.Cookie{Name: "theme", Value: "dark"})
	for k, v := range header {
		r.Header.Set(k, v)
	}
	if body != "" {
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	}
	rw := httptest.NewRecorder()
	h.web.ServeHTTP(rw, r)
	return rw
}

var browser = map[string]string{"Accept": "text/html", "Sec-Fetch-Mode": "navigate"}

func TestOnlyTheOwnerOpensASession(t *testing.T) {
	h := newWebHarness(t, newSession("s-a", "alice", "analysis"))
	h.updateStatus("s-a", func(s *Session) { s.Status.Phase = phaseRunning })
	for _, path := range []string{"/", "/api/session", "/_assets/x.js", "/_hub/status"} {
		if rw := h.request("GET", "s-a.hub.example.test", path, "bob", nil, ""); rw.Code != http.StatusNotFound {
			t.Errorf("bob on %s: %d, want 404", path, rw.Code)
		}
		if rw := h.request("GET", "s-a.hub.example.test", path, "", nil, ""); rw.Code != http.StatusUnauthorized {
			t.Errorf("no login on %s: %d, want 401", path, rw.Code)
		}
	}
	if rw := h.request("GET", "s-a.hub.example.test", "/", "", browser, ""); rw.Code != http.StatusFound ||
		!strings.HasPrefix(rw.Header().Get("Location"), "https://hub.example.test/login?next=") {
		t.Errorf("a browser without login: %d %s, want a redirect to the login", rw.Code, rw.Header().Get("Location"))
	}
	if len(h.seen) != 0 {
		t.Fatalf("%d requests reached the actor", len(h.seen))
	}
}

func TestATamperedOrExpiredLoginIsRefused(t *testing.T) {
	h := newWebHarness(t, newSession("s-a", "alice", "analysis"))
	good := h.web.sign("alice", h.now.Add(time.Hour))
	for _, value := range []string{
		strings.Replace(good, good[:4], "Ym9i", 1), // another owner, same MAC
		h.web.sign("alice", h.now.Add(-time.Minute)),
	} {
		r := httptest.NewRequest("GET", "https://s-a.hub.example.test/_hub/status", nil)
		r.AddCookie(&http.Cookie{Name: authCookie, Value: value})
		if _, ok := h.web.owner(r); ok {
			t.Errorf("accepted %q", value)
		}
	}
}

func TestTheProxyAddsBasicAuthAndKeepsTheLoginFromTheActor(t *testing.T) {
	h := newWebHarness(t, newSession("s-a", "alice", "analysis"))
	h.updateStatus("s-a", func(s *Session) { s.Status.Phase = phaseRunning })
	rw := h.request("GET", "s-a.hub.example.test", "/api/session/active", "alice", map[string]string{"Authorization": "Basic Zm9vOmJhcg=="}, "")
	if rw.Code != http.StatusOK || len(h.seen) != 1 {
		t.Fatalf("code %d, %d upstream requests", rw.Code, len(h.seen))
	}
	got := h.seen[0]
	if got.Header.Get("ate-target-actor") != "sessions/s-a" {
		t.Errorf("ate-target-actor = %q", got.Header.Get("ate-target-actor"))
	}
	if user, pw, _ := got.BasicAuth(); user != "opencode" || pw != "pw" {
		t.Errorf("basic auth = %s:%s, want the OpenCode password", user, pw)
	}
	if _, err := got.Cookie(authCookie); err == nil {
		t.Error("the login cookie reached the actor")
	}
	if _, err := got.Cookie("theme"); err != nil {
		t.Error("other cookies were dropped")
	}
	if got.URL.Path != "/api/session/active" {
		t.Errorf("path = %s", got.URL.Path)
	}
}

func TestReconnectsAreHeldBackWhileTheActorSleeps(t *testing.T) {
	h := newWebHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", suspended)
	h.updateStatus("s-a", func(s *Session) { s.Status.Phase = phaseSuspended })
	for _, path := range []string{"/api/event", "/api/session", "/_assets/index.js"} {
		rw := h.request("GET", "s-a.hub.example.test", path, "alice", map[string]string{"Accept": "text/event-stream"}, "")
		if rw.Code != http.StatusServiceUnavailable || rw.Header().Get("Retry-After") == "" {
			t.Errorf("%s: %d, want 503 with Retry-After", path, rw.Code)
		}
	}
	if len(h.seen) != 0 || len(h.session("s-a").Status.Inbox) != 0 {
		t.Fatal("a reconnect reached the actor or queued a wake")
	}
	h.tick()
	if h.ate.called("resume s-a") || h.ate.called("create s-a") {
		t.Fatalf("a reconnect woke the actor: %v", h.ate.calls)
	}
}

func TestTheSleepingPageShowsTheTranscriptAndQueuesAMessage(t *testing.T) {
	h := newWebHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", running)
	h.oc.perms["s-a"] = []Permission{{ID: "per_1", SessionID: "ses_1", Action: "edit"}}
	h.oc.active["s-a"] = map[string]bool{"ses_1": true}
	h.tick()
	h.now = h.now.Add(time.Hour)
	h.tick() // idle: the transcript is saved and the actor suspended

	rw := h.request("GET", "s-a.hub.example.test", "/", "alice", browser, "")
	body := rw.Body.String()
	if rw.Code != http.StatusOK || !strings.Contains(body, "look at the logs") || !strings.Contains(body, `value="per_1"`) {
		t.Fatalf("code %d, body %s", rw.Code, body)
	}

	origin := map[string]string{"Origin": "https://s-a.hub.example.test"}
	if rw := h.request("POST", "s-a.hub.example.test", "/_hub/message", "alice", map[string]string{"Origin": "https://s-b.hub.example.test"}, "text=hi"); rw.Code != http.StatusForbidden {
		t.Fatalf("a post from another origin: %d, want 403", rw.Code)
	}
	if rw := h.request("POST", "s-a.hub.example.test", "/_hub/message", "alice", origin, "session=ses_1&text=continue"); rw.Code != http.StatusSeeOther {
		t.Fatalf("post: %d %s", rw.Code, rw.Body)
	}
	inbox := h.session("s-a").Status.Inbox
	if len(inbox) != 1 || inbox[0].Text != "continue" || !strings.HasPrefix(inbox[0].ID, "msg_") {
		t.Fatalf("inbox = %+v", inbox)
	}
	h.tick()
	if !h.ate.called("resume s-a") {
		t.Fatal("a queued message did not wake the actor")
	}
}

func TestTheLoginRedirectsOnlyToThisSite(t *testing.T) {
	w := newWebHarness(t).web
	for next, want := range map[string]bool{
		"/":                                   true,
		"https://s-a.hub.example.test/x?y=1":  true,
		"//evil.example.test/":                false,
		"https://evil.example.test/":          false,
		"https://a.b.hub.example.test/":       false,
		"http://s-a.hub.example.test/":        false,
		"https://s-a.hub.example.test:8443/":  false,
		"https://u@s-a.hub.example.test/":     false,
		"https://hub.example.test.evil.test/": false,
	} {
		if got := w.safeNext(next); got != want {
			t.Errorf("safeNext(%q) = %v", next, got)
		}
	}
}

func TestANewSessionIsRefusedWhenTheQueueIsFull(t *testing.T) {
	h := newWebHarness(t, newSession("s-a", "alice", "analysis"))
	h.cfg.Pool.QueueLength = 1
	origin := map[string]string{"Origin": "https://hub.example.test"}
	if rw := h.request("POST", "hub.example.test", "/sessions", "bob", origin, "profile=analysis"); rw.Code != http.StatusServiceUnavailable {
		t.Fatalf("code %d, want 503", rw.Code)
	}
	h.cfg.Pool.QueueLength = 10
	rw := h.request("POST", "hub.example.test", "/sessions", "bob", origin, "profile=fix")
	if rw.Code != http.StatusSeeOther || !strings.HasSuffix(rw.Header().Get("Location"), ".hub.example.test/") {
		t.Fatalf("code %d, location %s", rw.Code, rw.Header().Get("Location"))
	}
	var list SessionList
	_ = h.kube.List(t.Context(), &list)
	for _, s := range list.Items {
		if s.Spec.Owner == "bob" && (s.Spec.Profile != "fix" || len(s.Spec.Connectors) != 1) {
			t.Fatalf("session = %+v, want the profile and its connectors", s.Spec)
		}
	}
}
