package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"testing/fstest"
	"testing/iotest"
	"time"

	"github.com/andybalholm/brotli"
	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/grpc"
	"k8s.io/client-go/dynamic"
	"k8s.io/client-go/rest"
)

const (
	taskA, taskB = "t00000000000a", "t00000000000b"
	commit       = "0123456789abcdef0123456789abcdef01234567"
	actorA       = taskA + "-" + commit
	uidA, uidB   = "aaaaaaaa-0000-4000-8000-000000000000", "bbbbbbbb-0000-4000-8000-000000000000"
	hostA        = taskA + ".tasks.example.test"
	bundleURI    = "/tasks/" + taskA + "/bundle"
)

type object = map[string]any

func record(id, user, uid string, expires time.Time) object {
	return object{"apiVersion": "bbaliyan.github.io/v1alpha1", "kind": "AgentTask",
		"metadata": object{"name": id, "namespace": "ns"},
		"spec":     object{"webUser": user, "actorUID": uid, "baseCommit": commit, "expiresAt": expires.Format(time.RFC3339)}}
}

// kubeAPI answers the list, watch and get requests of the gate.
type kubeAPI struct {
	mu      sync.Mutex
	records map[string]object
	down    bool
	frozen  bool // the watch sends nothing, and no list answers: a connection that hangs
	events  chan object
}

func (k *kubeAPI) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	k.mu.Lock()
	down, frozen := k.down, k.frozen
	k.mu.Unlock()
	name := strings.TrimPrefix(r.URL.Path, "/apis/bbaliyan.github.io/v1alpha1/namespaces/ns/agenttasks")
	w.Header().Set("Content-Type", "application/json")
	switch {
	case down:
		http.Error(w, "down", http.StatusServiceUnavailable)
	case frozen:
		<-r.Context().Done()
	case r.URL.Query().Get("watch") != "":
		w.WriteHeader(http.StatusOK)
		w.(http.Flusher).Flush()
		end := time.After(relist)
		for {
			select {
			case e := <-k.events:
				_ = json.NewEncoder(w).Encode(e)
				w.(http.Flusher).Flush()
			case <-end:
				return
			case <-r.Context().Done():
				return
			}
		}
	case name == "":
		k.mu.Lock()
		defer k.mu.Unlock()
		items := []object{}
		for _, o := range k.records {
			items = append(items, o)
		}
		_ = json.NewEncoder(w).Encode(object{"apiVersion": "bbaliyan.github.io/v1alpha1", "kind": "AgentTaskList", "metadata": object{"resourceVersion": "1"}, "items": items})
	default:
		k.mu.Lock()
		defer k.mu.Unlock()
		o, ok := k.records[name[1:]]
		if !ok {
			w.WriteHeader(http.StatusNotFound)
			o = object{"apiVersion": "v1", "kind": "Status", "status": "Failure", "reason": "NotFound", "code": 404}
		}
		_ = json.NewEncoder(w).Encode(o)
	}
}

func (k *kubeAPI) set(change func()) {
	k.mu.Lock()
	defer k.mu.Unlock()
	change()
}

type actors struct {
	mu    sync.Mutex
	uid   map[string]string
	state map[string]ateapi.ActorState
	down  bool
}

func (a *actors) GetActor(_ context.Context, in *ateapi.GetActorRequest, _ ...grpc.CallOption) (*ateapi.Actor, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	name := in.GetActor().GetName()
	if a.down || in.GetActor().GetAtespace() != "a" || a.uid[name] == "" {
		return nil, fmt.Errorf("no answer")
	}
	return &ateapi.Actor{Metadata: &ateapi.ResourceMetadata{Uid: a.uid[name]}, Status: &ateapi.ActorStatus{State: a.state[name]}}, nil
}

type lab struct {
	*testing.T
	gate   *taskGate
	kube   *kubeAPI
	actors *actors
	seen   atomic.Int64 // requests that reached the router, each of which wakes an actor
	last   atomic.Pointer[http.Request]
	actor  http.HandlerFunc
}

func newLab(t *testing.T) *lab {
	t.Parallel()
	l := &lab{T: t}
	soon := time.Now().Add(time.Hour)
	l.kube = &kubeAPI{events: make(chan object), records: map[string]object{taskA: record(taskA, "ann", uidA, soon), taskB: record(taskB, "ann", uidB, soon)}}
	l.actors = &actors{uid: map[string]string{actorA: uidA, taskB + "-" + commit: uidB},
		state: map[string]ateapi.ActorState{actorA: ateapi.ActorState_ACTOR_STATE_RUNNING, taskB + "-" + commit: ateapi.ActorState_ACTOR_STATE_RUNNING}}
	l.actor = func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, "{}")
	}
	router := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		l.seen.Add(1)
		l.last.Store(r)
		l.actor(w, r)
	}))
	kube := httptest.NewServer(l.kube)
	client, err := dynamic.NewForConfig(&rest.Config{Host: kube.URL, QPS: 1000, Burst: 1000})
	if err != nil {
		t.Fatal(err)
	}
	ui, err := loadUI(fstest.MapFS{"index.html": {Data: []byte("page")}, "app.js": {Data: compressed("app")}})
	if err != nil {
		t.Fatal(err)
	}
	l.gate = &taskGate{bundleTimeout: time.Minute, probeTimeout: time.Minute, records: newTaskRecords(client.Resource(agentTasks).Namespace("ns")), ate: l.actors,
		reviews: true, routerAddr: router.Listener.Addr().String(), atespace: "a",
		baseHost: "tasks.example.test", userHeader: "X-Auth-Request-User", password: "pw", ui: ui, woke: map[string]time.Time{}}
	l.gate.setRouter(router.Client().Transport.(*http.Transport))
	ctx, stop := context.WithCancel(context.Background())
	go l.gate.records.run(ctx)
	t.Cleanup(func() {
		stop()
		router.CloseClientConnections()
		router.Close()
		kube.CloseClientConnections()
		kube.Close()
	})
	l.eventually("the records are read", func() bool { _, err := l.gate.records.find(taskA); return err == nil })
	return l
}

func (l *lab) eventually(what string, ok func() bool) {
	l.Helper()
	for range 400 {
		if ok() {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	l.Fatalf("not in time: %s", what)
}

// send sends what the page of task A sends, with changes. An empty value removes a header.
func (l *lab) send(method, uri string, changes ...string) *http.Response {
	l.Helper()
	w := httptest.NewRecorder()
	func() {
		defer func() { _ = recover() }()
		l.gate.web(w, browserRequest(method, uri, changes...))
	}()
	return w.Result()
}

func browserRequest(method, uri string, changes ...string) *http.Request {
	r := httptest.NewRequest(method, "/", nil)
	r.RequestURI, r.Host = uri, hostA
	r.Header = http.Header{"X-Auth-Request-User": {"ann"}, "Sec-Fetch-Site": {"same-origin"}, "Sec-Fetch-Dest": {"empty"}, "Accept-Encoding": {"gzip, br"}}
	if method != "GET" {
		r.Header.Set("Origin", "https://"+hostA)
	}
	for i := 0; i+1 < len(changes); i += 2 {
		switch {
		case changes[i] == "Host":
			r.Host = changes[i+1]
		case changes[i+1] == "":
			r.Header.Del(changes[i])
		default:
			r.Header.Set(changes[i], changes[i+1])
		}
	}
	return r
}

func (l *lab) refused(what string, got *http.Response, code int) {
	l.Helper()
	if got.StatusCode != code {
		l.Errorf("%s: got %d, want %d", what, got.StatusCode, code)
	}
	if n := l.seen.Load(); n != 0 {
		l.Errorf("%s: %d requests reached the actor", what, n)
	}
	l.seen.Store(0)
}

// pastExpiry moves the clock over the end of the unchanged records, with a fresh local copy.
func (l *lab) pastExpiry() {
	l.gate.records.mu.Lock()
	defer l.gate.records.mu.Unlock()
	l.gate.records.now = func() time.Time { return time.Now().Add(61 * time.Minute) }
	l.gate.records.proven = l.gate.records.now()
}

func (l *lab) sleepActor() { l.actorState(ateapi.ActorState_ACTOR_STATE_SUSPENDED) }

func (l *lab) actorState(state ateapi.ActorState) {
	l.actors.mu.Lock()
	defer l.actors.mu.Unlock()
	l.actors.state[actorA] = state
}

func TestTheUserOfTheTaskReachesTheActor(t *testing.T) {
	l := newLab(t)
	for _, r := range [][2]string{{"GET", "/api/session?limit=5"}, {"POST", "/api/session"}, {"POST", "/api/session/ses_1/prompt"}, {"GET", "/api/fs/read/a%20b/c.txt"}} {
		if got := l.send(r[0], r[1]); got.StatusCode != 200 {
			t.Errorf("%v: got %d", r, got.StatusCode)
		}
		if got := l.last.Load().RequestURI; got != r[1] {
			t.Errorf("the actor got %s, want %s", got, r[1])
		}
	}
}

func TestAnUnknownHostIsRefusedBeforeTheActor(t *testing.T) {
	l := newLab(t)
	for _, host := range []string{"", "tasks.example.test", "t0000000000ff.tasks.example.test", taskA + ".evil.example.test", taskA, taskA + "." + hostA, strings.ToUpper(taskA) + ".tasks.example.test", hostA + ":443"} {
		l.refused(host, l.send("GET", "/api/info", "Host", host), 404)
	}
}

func TestAnotherUserIsRefusedBeforeTheActor(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	for _, user := range []string{"", "bob", "Ann", "ann ", "ann,bob"} {
		l.refused("API as "+user, l.send("POST", "/api/session", "X-Auth-Request-User", user), 403)
		l.refused("page as "+user, l.send("GET", "/", "X-Auth-Request-User", user), 403)
	}
	r := browserRequest("GET", "/api/info")
	r.Header.Add("X-Auth-Request-User", "bob")
	w := httptest.NewRecorder()
	l.gate.web(w, r)
	l.refused("two user headers", w.Result(), 403)
}

func TestAPageOfAnotherTaskOrSiteCannotCallTheActor(t *testing.T) {
	l := newLab(t)
	b := "https://" + taskB + ".tasks.example.test"
	for name, r := range map[string]*http.Response{
		"write from task B":           l.send("POST", "/api/session", "Origin", b, "Sec-Fetch-Site", "same-site"),
		"write with a forged site":    l.send("POST", "/api/session", "Origin", b),
		"write with no origin":        l.send("POST", "/api/session", "Origin", ""),
		"write with the origin null":  l.send("POST", "/api/session", "Origin", "null"),
		"write from http":             l.send("POST", "/api/session", "Origin", "http://"+hostA),
		"delete from task B":          l.send("DELETE", "/api/session/ses_1", "Origin", b),
		"read from task B":            l.send("GET", "/api/session", "Origin", b),
		"no-cors read from task B":    l.send("GET", "/api/session", "Sec-Fetch-Site", "same-site"),
		"read from another site":      l.send("GET", "/api/session", "Sec-Fetch-Site", "cross-site"),
		"read with no fetch metadata": l.send("GET", "/api/session", "Sec-Fetch-Site", ""),
		"WebSocket from task B":       l.send("GET", "/api/event", "Origin", b, "Upgrade", "websocket", "Connection", "Upgrade"),
		"WebSocket from its own page": l.send("GET", "/api/event", "Origin", "https://"+hostA, "Upgrade", "websocket", "Connection", "Upgrade"),
		"WebSocket without an origin": l.send("GET", "/api/event", "Upgrade", "websocket", "Connection", "Upgrade", "Sec-Fetch-Site", ""),
	} {
		l.refused(name, r, 403)
	}
}

func TestAnAnswerOfTheActorCannotBeAPageAFrameAScriptOrAWorker(t *testing.T) {
	l := newLab(t)
	for _, dest := range []string{"", "document", "iframe", "frame", "embed", "object", "script", "style", "worker", "sharedworker", "serviceworker", "manifest", "font"} {
		l.refused("destination "+dest, l.send("GET", "/api/fs/read/x.html", "Sec-Fetch-Dest", dest), 403)
	}
	l.refused("service worker", l.send("GET", "/api/fs/read/sw.js", "Service-Worker", "script"), 403)
	if got := l.send("GET", "/api/fs/read/a.png", "Sec-Fetch-Dest", "image"); got.StatusCode != 200 {
		t.Errorf("an image got %d", got.StatusCode)
	}
}

func TestOnlyTheListedRequestsReachTheActor(t *testing.T) {
	l := newLab(t)
	for _, uri := range []string{
		"/api/plugin/gui", "/api/experimental/client-mcp", "/api/experimental/client-mcp/token", "/api/experimental/browser/tunnel",
		"/api/experimental/machine", "/api/experimental/machine/link", "/api/pair", "/api/credential", "/api/experimental/artifacts",
		"/api/experimental/persistent-pty/x/connect", "/api/pty", "/api/pty/x/connect", "/api/shell", "/api/rpc/opencode.goal/get",
		"/api/experimental/config", "/api/experimental/secret", "/api/session/ses_1/shell", "/api/worktree", "/api/debug/location",
		"/api", "/api/", "/api/nope", "/api/info/", "/api/infox", "/api//info", "/API/info",
		// Another spelling of a path must not pass one path here and reach another in OpenCode.
		"/api/fs/read/../../pair", "/api/fs/read/%2e%2e/%2e%2e/pair", "/api/fs/read/..%2f..%2fpair", "/api/fs/read/..%5c..%5cpair",
		"/api/fs/read/a%2fb", "/api/fs/read//etc/passwd", "/api/fs/read/a/./b", "/api/fs/read/a%00", "/api/fs/read/a%0d%0ab", "/api/fs/read/%zz",
		"/api/%69nfo", "/api/session/ses_1/prompt/..%2f..%2f..%2fpair", "/api/session/ses_1%2f..%2fpair", "/api/session/ses_1/../../pair",
		"/api/pair%3f", "/api/info;/../pair", "//evil.example.test/api/info", "https://" + hostA + "/api/info",
	} {
		for _, method := range []string{"GET", "POST"} {
			l.refused(method+" "+uri, l.send(method, uri), 404)
		}
	}
	for _, r := range [][2]string{{"POST", "/api/info"}, {"PUT", "/api/session"}, {"DELETE", "/api/config"}, {"HEAD", "/api/info"}, {"OPTIONS", "/api/session"}, {"CONNECT", "/api/info"}, {"GET", "/api/session/ses_1/prompt"}, {"POST", "/api/integration"}} {
		l.refused(r[0]+" "+r[1], l.send(r[0], r[1]), 404)
	}
}

func TestTheActorGetsNoCookieNoLoginAndNoHeaderOfTheClient(t *testing.T) {
	l := newLab(t)
	l.send("POST", "/api/session", "Cookie", "login=secret", "Authorization", "Bearer secret", "Ate-Target-Actor", "b/other",
		"X-Forwarded-User", "ann", "X-Forwarded-For", "192.0.2.1", "X-Auth-Request-Access-Token", "secret", "X-Opencode-Directory", "/", "Content-Type", "application/json")
	got := l.last.Load().Header.Clone()
	for name, want := range map[string]string{"Ate-Target-Actor": "a/" + actorA, "Authorization": "Basic b3BlbmNvZGU6cHc=", "Content-Type": "application/json", "User-Agent": "task-gate"} {
		if v := got.Values(name); len(v) != 1 || v[0] != want {
			t.Errorf("%s is %q, want %q", name, v, want)
		}
		got.Del(name)
	}
	got.Del("Content-Length")
	if len(got) > 0 {
		t.Errorf("the actor also got %v", got)
	}
}

func TestTheAnswerOfAHostileActorIsOnlyData(t *testing.T) {
	l := newLab(t)
	l.actor = func(w http.ResponseWriter, _ *http.Request) {
		for name, v := range map[string]string{"Set-Cookie": "a=1", "Access-Control-Allow-Origin": "*", "Content-Security-Policy": "default-src *", "Location": "https://evil.example.test",
			"Refresh": "0; url=https://evil.example.test", "Link": "</x>; rel=preload", "Service-Worker-Allowed": "/", "Clear-Site-Data": `"*"`, "Cache-Control": "max-age=9999999", "Content-Type": "text/html", "Trailer": "Set-Cookie"} {
			w.Header().Set(name, v)
		}
		w.WriteHeader(http.StatusEarlyHints)
		_, _ = io.WriteString(w, "<script>")
	}
	server := httptest.NewServer(http.HandlerFunc(l.gate.web))
	defer server.Close()
	conn, err := net.Dial("tcp", server.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprintf(conn, "GET /api/fs/read/x HTTP/1.1\r\nHost: %s\r\nX-Auth-Request-User: ann\r\nSec-Fetch-Site: same-origin\r\nSec-Fetch-Dest: empty\r\nConnection: close\r\n\r\n", hostA)
	raw, _ := io.ReadAll(conn)
	if !strings.HasPrefix(string(raw), "HTTP/1.1 200 ") {
		t.Errorf("the first answer is not the final one: %.60q", raw)
	}
	got, err := http.ReadResponse(bufio.NewReader(strings.NewReader(string(raw))), nil)
	if err != nil {
		t.Fatal(err)
	}
	_, _ = io.ReadAll(got.Body)
	got.Header.Del("Date")
	got.Header.Del("Content-Length")
	got.Header.Del("Connection")
	want := http.Header{"Content-Type": {"application/octet-stream"}, "Content-Security-Policy": {"sandbox; default-src 'none'"}, "X-Content-Type-Options": {"nosniff"},
		"Cache-Control": {"no-store"}, "Cross-Origin-Resource-Policy": {"same-origin"}}
	if fmt.Sprint(got.Header) != fmt.Sprint(want) || len(got.Trailer) > 0 {
		t.Errorf("got %v and trailers %v\nwant %v", got.Header, got.Trailer, want)
	}
}

func TestARedirectOfTheActorIsAnError(t *testing.T) {
	l := newLab(t)
	for _, code := range []int{301, 302, 304, 307, 308} {
		l.actor = func(w http.ResponseWriter, _ *http.Request) {
			w.Header().Set("Location", "https://evil.example.test")
			w.WriteHeader(code)
		}
		if got := l.send("GET", "/api/info"); got.StatusCode != 502 || got.Header.Get("Location") != "" {
			t.Errorf("%d became %d with the location %q", code, got.StatusCode, got.Header.Get("Location"))
		}
	}
}

func TestOnlyPlainTypesKeepTheirType(t *testing.T) {
	for in, want := range map[string]string{"application/json; charset=utf-8": "application/json", "text/plain;x=1, text/html": "text/plain", `text/plain; x="`: "text/plain", "text/event-stream": "text/event-stream", "image/png": "image/png",
		"text/html": "application/octet-stream", "image/svg+xml": "application/octet-stream", "text/javascript": "application/octet-stream", "": "application/octet-stream",
		"application/jsonx": "application/octet-stream", "text/plain, text/html": "application/octet-stream", "Text/HTML": "application/octet-stream"} {
		if got := safeType(in); got != want {
			t.Errorf("%q became %q, want %q", in, got, want)
		}
	}
}

func TestAClosedTaskIsRefusedAtOnceAndStaysSuspended(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	l.kube.set(func() { delete(l.kube.records, taskA) })
	// The local copy still holds the record, as it does while the watch lags.
	var wg sync.WaitGroup
	for range 200 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if got := l.send("POST", "/api/session"); got.StatusCode == 200 {
				t.Errorf("a request passed")
			}
		}()
	}
	wg.Wait()
	if n := l.seen.Load(); n != 0 {
		t.Errorf("%d requests reached the suspended actor", n)
	}
	l.kube.events <- object{"type": "DELETED", "object": record(taskA, "ann", uidA, time.Now().Add(time.Hour))}
	l.eventually("the watch closes the task", func() bool { return l.send("GET", "/").StatusCode == 404 })
	l.refused("API of a closed task", l.send("POST", "/api/session"), 404)
	l.eventually("task B stays open", func() bool { _, err := l.gate.records.find(taskB); return err == nil })
}

func TestARecordThatIsBeingDeletedIsClosed(t *testing.T) {
	l := newLab(t)
	o := record(taskA, "ann", uidA, time.Now().Add(time.Hour))
	o["metadata"].(object)["deletionTimestamp"] = "2026-01-01T00:00:00Z"
	l.kube.events <- object{"type": "MODIFIED", "object": o}
	l.eventually("the task is closed", func() bool { return l.send("GET", "/api/info").StatusCode == 404 })
}

func TestAnExpiredTaskIsRefusedWithTheControlPlaneDownAndManyRequests(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	l.kube.set(func() { l.kube.down = true })
	l.actors.mu.Lock()
	l.actors.down = true
	l.actors.mu.Unlock()
	l.gate.records.mu.Lock()
	old := l.gate.records.tasks[taskA]
	old.expires = time.Now().Add(-time.Millisecond)
	l.gate.records.tasks[taskA] = old
	l.gate.records.mu.Unlock()
	var wg sync.WaitGroup
	for range 200 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if got := l.send("POST", "/api/session").StatusCode; got != 404 && got != 503 {
				t.Errorf("got %d", got)
			}
		}()
	}
	wg.Wait()
	l.refused("page of an expired task", l.send("GET", "/"), 404)
}

func TestEveryTaskIsRefusedWhenTheRecordsAreOlderThanTheLimit(t *testing.T) {
	for name, fail := range map[string]func(*kubeAPI){"the API server is down": func(k *kubeAPI) { k.down = true }, "the API server hangs": func(k *kubeAPI) { k.frozen = true }} {
		t.Run(name, func(t *testing.T) {
			l := newLab(t)
			l.kube.set(func() { fail(l.kube) })
			var skew atomic.Int64
			l.gate.records.mu.Lock()
			l.gate.records.now = func() time.Time { return time.Now().Add(time.Duration(skew.Load())) }
			proven := l.gate.records.proven
			l.gate.records.mu.Unlock()
			skew.Store(int64(proven.Add(maxAge - time.Second).Sub(time.Now())))
			if got := l.send("GET", "/api/info").StatusCode; got != 200 {
				t.Errorf("within the limit: got %d", got)
			}
			l.seen.Store(0)
			skew.Store(int64(proven.Add(maxAge + time.Second).Sub(time.Now())))
			l.refused("API", l.send("GET", "/api/info"), 503)
			l.refused("page", l.send("GET", "/"), 503)
			w := httptest.NewRecorder()
			l.gate.bundle(w, plainGet(bundleURI))
			l.refused("bundle", w.Result(), 503)
		})
	}
}

func TestTheRecordsRecoverAfterAnOutageAndAMissedClose(t *testing.T) {
	l := newLab(t)
	l.kube.set(func() { l.kube.down = true; delete(l.kube.records, taskA) })
	time.Sleep(relist + time.Second)
	l.kube.set(func() { l.kube.down = false })
	l.eventually("the list closes the task", func() bool { return l.send("GET", "/").StatusCode == 404 })
}

func TestAnOpenStreamEndsWhenTheTaskCloses(t *testing.T) {
	for name, end := range map[string]func(*lab){
		"closed": func(l *lab) {
			l.kube.events <- object{"type": "DELETED", "object": record(taskA, "ann", uidA, time.Now())}
		},
		"expired": func(l *lab) { l.pastExpiry() },
		"stale": func(l *lab) {
			l.gate.records.mu.Lock()
			l.gate.records.now = func() time.Time { return time.Now().Add(-time.Hour) }
			l.gate.records.proven = time.Now().Add(-2 * time.Hour)
			l.gate.records.mu.Unlock()
		},
	} {
		t.Run(name, func(t *testing.T) {
			l := newLab(t)
			gone := make(chan struct{})
			l.actor = func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Content-Type", "text/event-stream")
				_, _ = io.WriteString(w, "data: 1\n\n")
				w.(http.Flusher).Flush()
				<-r.Context().Done()
				close(gone)
			}
			server := httptest.NewServer(http.HandlerFunc(l.gate.web))
			defer server.Close()
			r := browserRequest("GET", "/api/event")
			r.URL, _ = r.URL.Parse(server.URL + "/api/event")
			r.RequestURI = ""
			got, err := http.DefaultTransport.RoundTrip(r)
			if err != nil {
				t.Fatal(err)
			}
			defer got.Body.Close()
			if _, err := io.ReadFull(got.Body, make([]byte, 9)); err != nil {
				t.Fatalf("the stream did not start: %v", err)
			}
			end(l)
			for what, wait := range map[string]func(){"the browser": func() { _, _ = io.ReadAll(got.Body) }, "the actor": func() { <-gone }} {
				done := make(chan struct{})
				go func() { wait(); close(done) }()
				select {
				case <-done:
				case <-time.After(4 * time.Second):
					t.Errorf("the stream of %s is still open", what)
				}
			}
		})
	}
}

func TestAnUnknownStateOrAnotherActorIsRefused(t *testing.T) {
	l := newLab(t)
	set := func(uid string, state ateapi.ActorState, down bool) {
		l.actors.mu.Lock()
		defer l.actors.mu.Unlock()
		l.actors.uid[actorA], l.actors.state[actorA], l.actors.down = uid, state, down
	}
	set(uidB, ateapi.ActorState_ACTOR_STATE_RUNNING, false)
	l.refused("an actor with another UID", l.send("GET", "/api/info"), 404)
	set("", ateapi.ActorState_ACTOR_STATE_RUNNING, false)
	l.refused("no actor", l.send("GET", "/api/info"), 503)
	set(uidA, ateapi.ActorState_ACTOR_STATE_RUNNING, true)
	l.refused("the Substrate API is down", l.send("GET", "/api/info"), 503)
	for _, state := range []ateapi.ActorState{ateapi.ActorState_ACTOR_STATE_UNSPECIFIED, ateapi.ActorState_ACTOR_STATE_CRASHED, ateapi.ActorState_ACTOR_STATE_DELETING, ateapi.ActorState_ACTOR_STATE_REVERTING, 99} {
		set(uidA, state, false)
		l.refused(state.String(), l.send("POST", "/api/session"), 503)
	}
}

func TestAnOpenTabDoesNotWakeTheActor(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	for path := range backgroundRequests {
		l.refused(path, l.send("GET", path), 503)
	}
	if got := l.send("GET", "/").StatusCode; got != 200 {
		t.Errorf("the page got %d", got)
	}
	// The service worker of the UI answers a second load, so the page itself can wake nothing.
	l.refused("the page is no wake", l.send("GET", "/api/info"), 503)
	for _, path := range []string{"/api/location", "/api/info"} { // what a page load sends
		if got := l.send("GET", path).StatusCode; got != 200 {
			t.Errorf("a page load got %d for %s", got, path)
		}
	}
}

func TestATabThatWasBusyDoesNotWakeTheActorAfterASuspend(t *testing.T) {
	l := newLab(t)
	for _, uri := range []string{"/api/project", "/api/session"} {
		l.send("GET", uri)
	}
	l.seen.Store(0)
	l.sleepActor()
	l.refused("the event stream connects again", l.send("GET", "/api/event"), 503)
}

func TestATabDoesNotWakeTheActorAgainAfterAWakeAndASuspend(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	l.send("POST", "/api/session")
	l.actorState(ateapi.ActorState_ACTOR_STATE_RUNNING)
	l.send("GET", "/api/info")
	l.seen.Store(0)
	l.sleepActor()
	l.refused("the event stream connects again", l.send("GET", "/api/event"), 503)
}

func TestATaskThatClosesWhileTheControlPlaneAnswersGetsNoRequest(t *testing.T) {
	for name, end := range map[string]func(*lab){
		"closed":        func(l *lab) { delete(l.gate.records.tasks, taskA) },
		"another actor": func(l *lab) { o := l.gate.records.tasks[taskA]; o.actorUID = uidB; l.gate.records.tasks[taskA] = o },
	} {
		t.Run(name, func(t *testing.T) {
			l := newLab(t)
			l.gate.ate = getActor(func(ctx context.Context, in *ateapi.GetActorRequest) (*ateapi.Actor, error) {
				l.gate.records.mu.Lock()
				defer l.gate.records.mu.Unlock()
				end(l)
				return l.actors.GetActor(ctx, in)
			})
			l.refused("a running actor", l.send("POST", "/api/session"), 404)
		})
	}
}

type getActor func(context.Context, *ateapi.GetActorRequest) (*ateapi.Actor, error)

func (f getActor) GetActor(ctx context.Context, in *ateapi.GetActorRequest, _ ...grpc.CallOption) (*ateapi.Actor, error) {
	return f(ctx, in)
}

func TestARequestWithTwoFetchHeadersIsRefused(t *testing.T) {
	l := newLab(t)
	for _, name := range []string{"Sec-Fetch-Site", "Sec-Fetch-Dest"} {
		r := browserRequest("GET", "/api/info")
		r.Header.Add(name, "cross-site")
		w := httptest.NewRecorder()
		l.gate.web(w, r)
		l.refused(name, w.Result(), 403)
	}
}

func TestTheUserHeaderIsNoHeaderThatAnActorGets(t *testing.T) {
	for _, name := range append([]string{"Authorization", "Cookie", "Host", "Origin", "User-Agent", "ate-target-actor", "Sec-Fetch-Site", "X-", ""}, forwardedHeaders...) {
		if userHeaderName.MatchString(name) {
			t.Errorf("%q is accepted", name)
		}
	}
	for _, name := range []string{"X-Auth-Request-User", "x-forwarded-user", "Remote-User"} {
		if !userHeaderName.MatchString(name) {
			t.Errorf("%q is refused", name)
		}
	}
}

func TestTheGateIsReadyOnlyWithFreshRecords(t *testing.T) {
	l := newLab(t)
	ready := func() int {
		w := httptest.NewRecorder()
		l.gate.ready(w, plainGet("/"))
		return w.Code
	}
	if got := ready(); got != 200 {
		t.Errorf("got %d", got)
	}
	l.gate.records = newTaskRecords(nil)
	if got := ready(); got != 503 {
		t.Errorf("before the first list: got %d", got)
	}
}

// oneConn is a listener with one connection.
type oneConn chan net.Conn

func (l oneConn) Accept() (net.Conn, error) {
	if c, ok := <-l; ok {
		return c, nil
	}
	return nil, net.ErrClosed
}
func (l oneConn) Close() error   { return nil }
func (l oneConn) Addr() net.Addr { return &net.TCPAddr{} }

func TestAClientThatDoesNotReadOrSendCannotHoldAConnection(t *testing.T) {
	const halfBody = "Content-Length: 9\r\n"
	for name, c := range map[string]struct {
		port        int
		uri, header string
		size        int64
		reads       bool
	}{
		"a bundle that nobody reads":        {1, bundleURI, "", maxBundle, false},
		"a small bundle that nobody reads":  {1, bundleURI, "", 10, false},
		"a bundle request with half a body": {1, bundleURI, halfBody, 10, true},
		"a probe that nobody reads":         {2, probeRequests[0], "", 10, false},
		"a probe request with half a body":  {2, probeRequests[0], halfBody, 10, true},
	} {
		t.Run(name, func(t *testing.T) {
			l := newLab(t)
			l.gate.bundleTimeout, l.gate.probeTimeout = 500*time.Millisecond, 500*time.Millisecond
			l.actor = func(w http.ResponseWriter, _ *http.Request) { _, _ = io.Copy(w, io.LimitReader(zeros{}, c.size)) }
			closed := make(chan struct{})
			server := l.gate.servers()[c.port]
			server.ConnState = func(_ net.Conn, s http.ConnState) {
				if s == http.StateClosed {
					close(closed)
				}
			}
			client, conn := net.Pipe() // no buffer, so each write waits for the client
			defer client.Close()
			listener := make(oneConn, 1)
			listener <- conn
			close(listener)
			go server.Serve(listener)
			fmt.Fprintf(client, "GET %s HTTP/1.1\r\nHost: x\r\nate-target-actor: a/%s\r\n%s\r\n", c.uri, actorA, c.header)
			if c.reads {
				go func() { _, _ = io.Copy(io.Discard, client) }()
			}
			select {
			case <-closed:
			case <-time.After(3 * time.Second):
				t.Error("the connection is still open")
			}
		})
	}
}

func TestATabDoesNotRenewTheWakeWindow(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	l.send("POST", "/api/session")
	opened := time.Now().Add(time.Second - wakeWindow)
	l.gate.mu.Lock()
	l.gate.woke[taskA] = opened
	l.gate.mu.Unlock()
	// The wake fails, so the actor stays suspended while the tab connects again.
	if got := l.send("GET", "/api/event").StatusCode; got != 200 {
		t.Errorf("in the window: got %d", got)
	}
	l.gate.mu.Lock()
	defer l.gate.mu.Unlock()
	if got := l.gate.woke[taskA]; !got.Equal(opened) {
		t.Errorf("the tab moved the window by %s", got.Sub(opened))
	}
}

func TestAWakeAsksTheAPIServerForTheRecord(t *testing.T) {
	l := newLab(t)
	l.sleepActor()
	if got := l.send("POST", "/api/session").StatusCode; got != 200 {
		t.Errorf("an open task got %d", got)
	}
	l.seen.Store(0)
	l.kube.set(func() { l.kube.records[taskA] = record(taskA, "bob", uidA, time.Now().Add(time.Hour)) })
	l.refused("a record of another user", l.send("POST", "/api/session"), 404)
	l.kube.set(func() { l.kube.down = true })
	l.refused("no answer of the API server", l.send("POST", "/api/session"), 503)
}

func TestTheUploadOfABrowserHasALimit(t *testing.T) {
	l := newLab(t)
	l.actor = func(w http.ResponseWriter, r *http.Request) { _, _ = io.Copy(io.Discard, r.Body) }
	r := browserRequest("POST", "/api/session")
	r.Body, r.ContentLength = io.NopCloser(io.LimitReader(zeros{}, maxUpload+1)), maxUpload+1
	w := httptest.NewRecorder()
	l.gate.web(w, r)
	if w.Code != 413 {
		t.Errorf("got %d", w.Code)
	}
}

func compressed(s string) []byte {
	var b bytes.Buffer
	w := brotli.NewWriter(&b)
	_, _ = w.Write([]byte(s))
	_ = w.Close()
	return b.Bytes()
}

type zeros struct{}

func (zeros) Read(b []byte) (int, error) { clear(b); return len(b), nil }

func TestThePageHasAStrictPolicyAndEveryOtherPathIsNotFound(t *testing.T) {
	l := newLab(t)
	got := l.send("GET", "/")
	body, _ := io.ReadAll(got.Body)
	if got.StatusCode != 200 || string(body) != "page" || got.Header.Get("Content-Security-Policy") != pagePolicy || got.Header.Get("X-Content-Type-Options") != "nosniff" {
		t.Errorf("got %d %q %v", got.StatusCode, body, got.Header)
	}
	if got := l.send("GET", "/app.js", "Accept-Encoding", "identity"); got.Header.Get("Content-Encoding") != "" {
		t.Errorf("a client that takes no brotli got %v", got.Header)
	} else if body, _ := io.ReadAll(got.Body); string(body) != "app" {
		t.Errorf("a client that takes no brotli got %q", body)
	}
	for _, uri := range []string{"/index.html", "/nope", "/openapi.json", "/auth/connect/x", "/app.js/", "/../app.js", "/%61pp.js", "//", "/session/x"} {
		l.refused(uri, l.send("GET", uri), 404)
	}
	l.refused("write to a file", l.send("POST", "/app.js"), 405)
}

func plainGet(uri string, headers ...string) *http.Request {
	r := httptest.NewRequest("GET", "/", nil)
	r.RequestURI, r.Header = uri, http.Header{}
	for i := 0; i+1 < len(headers); i += 2 {
		r.Header.Add(headers[i], headers[i+1])
	}
	return r
}

func TestThePublisherReadsOneFileOfAnOpenTask(t *testing.T) {
	l := newLab(t)
	l.actor = func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/html")
		w.Header().Set("Set-Cookie", "a=1")
		_, _ = io.WriteString(w, "bundle")
	}
	l.sleepActor()
	w := httptest.NewRecorder()
	l.gate.bundle(w, plainGet(bundleURI, "Cookie", "a=1", "Authorization", "Bearer x", "Range", "bytes=0-1"))
	if w.Code != 200 || w.Body.String() != "bundle" || w.Header().Get("Content-Type") != "application/octet-stream" || w.Header().Get("Set-Cookie") != "" {
		t.Errorf("got %d %q %v", w.Code, w.Body, w.Header())
	}
	if r := l.last.Load(); r.RequestURI != "/api/fs/read/.task/bundle" || r.Header.Get("Cookie") != "" || r.Header.Get("Range") != "" || r.Header.Get("Ate-Target-Actor") != "a/"+actorA {
		t.Errorf("the actor got %s %v", r.RequestURI, r.Header)
	}
	l.seen.Store(0)
	for _, uri := range []string{"/", bundleURI + "/", bundleURI + "?location=x", bundleURI + "/../x", "/tasks/" + taskA + "/bundle%2f..", "/tasks/" + taskA + "/other", "/tasks/../bundle", "/api/session", "/api/fs/read/.task/bundle", "/tasks/t0000000000ff/bundle"} {
		w := httptest.NewRecorder()
		l.gate.bundle(w, plainGet(uri))
		l.refused(uri, w.Result(), 404)
	}
	r := plainGet(bundleURI)
	r.Method = "POST"
	w = httptest.NewRecorder()
	l.gate.bundle(w, r)
	l.refused("POST", w.Result(), 404)
	l.actors.mu.Lock()
	l.actors.state[actorA] = ateapi.ActorState_ACTOR_STATE_RUNNING
	l.actors.mu.Unlock()
	l.kube.set(func() { delete(l.kube.records, taskA) })
	w = httptest.NewRecorder()
	l.gate.bundle(w, plainGet(bundleURI))
	l.refused("a task that has just closed", w.Result(), 404)
	l.kube.set(func() { l.kube.records[taskA] = record(taskA, "ann", uidA, time.Now().Add(time.Hour)) })
	l.pastExpiry()
	w = httptest.NewRecorder()
	l.gate.bundle(w, plainGet(bundleURI))
	l.refused("an expired task", w.Result(), 404)
}

func TestABundleThatIsTooLargeOrARedirectIsAnError(t *testing.T) {
	l := newLab(t)
	server := httptest.NewServer(http.HandlerFunc(l.gate.bundle))
	defer server.Close()
	for name, actor := range map[string]http.HandlerFunc{
		"announced": func(w http.ResponseWriter, _ *http.Request) {
			w.Header().Set("Content-Length", fmt.Sprint(maxBundle+1))
		},
		"endless":  func(w http.ResponseWriter, _ *http.Request) { _, _ = io.Copy(w, zeros{}) },
		"redirect": func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, "https://evil.example.test", 302) },
		"partial":  func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(206) },
	} {
		l.actor = actor
		got, err := http.Get(server.URL + bundleURI)
		if err == nil {
			_, err = io.Copy(io.Discard, got.Body)
			got.Body.Close()
		}
		if name == "announced" && got.StatusCode != 502 {
			t.Errorf("a bundle that announces its size got %d", got.StatusCode)
		}
		if err == nil && got.StatusCode != 502 {
			t.Errorf("%s: a complete answer with status %d", name, got.StatusCode)
		}
	}
}

func TestABundleThatBreaksOffAtTheLimitIsNotComplete(t *testing.T) {
	for name, c := range map[string]struct {
		end  error
		good bool
	}{"a read error": {io.ErrUnexpectedEOF, false}, "the end": {io.EOF, true}} {
		body := io.NopCloser(io.MultiReader(strings.NewReader("1234"), iotest.ErrReader(c.end)))
		err := limitedAnswer(httptest.NewRecorder(), "x/y", 4)(&http.Response{StatusCode: 200, ContentLength: -1, Body: body})
		if (err == nil) != c.good {
			t.Errorf("%s: got %v", name, err)
		}
	}
}

func TestTheProbeIsTwoRequestsAndRefusesASuspendedActor(t *testing.T) {
	l := newLab(t)
	probe := func(uri string, headers ...string) *http.Response {
		w := httptest.NewRecorder()
		l.gate.probe(w, plainGet(uri, headers...))
		return w.Result()
	}
	for _, uri := range probeRequests {
		if got := probe(uri, "ate-target-actor", "a/"+actorA).StatusCode; got != 200 || l.last.Load().RequestURI != uri {
			t.Errorf("%s: got %d", uri, got)
		}
	}
	l.seen.Store(0)
	for _, uri := range []string{"/", "/api/session", "/api/session?limit=100", "/api/session/active?x=1", "/api/session/active/", "/api/event", "/api/fs/read/.task/bundle"} {
		l.refused(uri, probe(uri, "ate-target-actor", "a/"+actorA), 404)
	}
	l.refused("no actor", probe(probeRequests[0]), 400)
	l.refused("two actors", probe(probeRequests[0], "ate-target-actor", "a/"+actorA, "ate-target-actor", "a/x"), 400)
	for _, target := range []string{"b/" + actorA, actorA, "a/" + taskA, "a/" + taskA + "-" + strings.Repeat("0", 40), "a/x"} {
		l.refused(target, probe(probeRequests[0], "ate-target-actor", target), 404)
	}
	l.sleepActor()
	l.gate.wake(taskA) // a request of the user has just woken it
	l.refused("a suspended actor", probe(probeRequests[0], "ate-target-actor", "a/"+actorA), 503)
}

func TestReviewUsesItsOwnDeadline(t *testing.T) {
	g := &taskGate{reviews: true}
	g.setRouter(&http.Transport{})
	if g.router.(*http.Transport).ResponseHeaderTimeout != 2*time.Minute {
		t.Fatal("web requests must keep their header deadline")
	}
	if g.reviewRouter.(*http.Transport).ResponseHeaderTimeout != 0 {
		t.Fatal("the wake timeout must not truncate a buffered review")
	}
}

func TestOnlyFreshReviewWithExpectedUIDCanWake(t *testing.T) {
	l := newLab(t)
	name := fmt.Sprintf("r-%d-internal-%s-%s", time.Now().Unix()+60, strings.Repeat("1", 16), strings.Repeat("a", 20))
	l.actors.uid[name] = uidA
	l.actors.state[name] = ateapi.ActorState_ACTOR_STATE_SUSPENDED
	send := func(id, uid string) int {
		req := httptest.NewRequest("POST", "/"+id, strings.NewReader("{}"))
		req.Header.Set("X-Review-UID", uid)
		req.Header.Set("Authorization", "client")
		req.Header.Set("Ate-Target-Actor", "b/other")
		w := httptest.NewRecorder()
		l.gate.review(w, req)
		return w.Code
	}
	if send(actorA, uidA) != 403 || send(name, uidB) != 403 || send(name+"?x", uidA) != 403 || l.seen.Load() != 0 {
		t.Fatal("unexpected wake")
	}
	if send(name, uidA) != 200 || l.last.Load().Header.Get("Ate-Target-Actor") != "a/"+name || l.last.Load().Header.Get("Authorization") != "" {
		t.Fatal("incorrect review route")
	}
}
