package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"k8s.io/client-go/dynamic"
	"k8s.io/client-go/rest"
)

const (
	maxUpload     = 32 << 20 // the body of one request of the browser, attachments included
	maxBundle     = 64 << 20
	bundleTimeout = 5 * time.Minute
	probeTimeout  = 30 * time.Second
	// recheck is how often an open request looks at its record again.
	recheck = time.Second
)

// taskGate is the only way to the actors of the type task. Every actor and all of its answers are hostile.
type taskGate struct {
	records              *taskRecords
	ate                  actorGetter
	router               http.RoundTripper
	routerAddr           string
	atespace, baseHost   string
	userHeader, password string
	ui                   http.Handler

	mu   sync.Mutex
	woke map[string]time.Time // task ID -> when the user last opened the page or sent a request that wakes the actor
}

func taskMain(args []string) {
	flags := flag.NewFlagSet("session-gate task", flag.ExitOnError)
	router := flags.String("router", "atenet-router.ate-system.svc:443", "address of atenet-router")
	routerCert := flags.String("router-cert", "/var/run/router/credential-bundle.pem", "pod certificate and key for the router")
	routerCA := flags.String("router-ca", "/var/run/router/ca.pem", "CA of the router")
	api := flags.String("api", "api.ate-system.svc:443", "address of ate-api-server")
	apiToken := flags.String("api-token", "/var/run/ate-api/token", "service account token for ate-api-server")
	apiCA := flags.String("api-ca", "/var/run/ate-api/ca.pem", "CA of ate-api-server")
	namespace := flags.String("namespace", "", "namespace of the AgentTasks")
	atespace := flags.String("atespace", "", "atespace of the actors")
	baseHost := flags.String("base-host", "", "a task has the host <task ID>.<base host>")
	userHeader := flags.String("user-header", "X-Auth-Request-User", "header of the ingress that names the verified user")
	password := flags.String("server-password", "", "password of the OpenCode server in the actors")
	ui := flags.String("ui", "/usr/share/session-gate/ui", "directory of the UI files")
	_ = flags.Parse(args)

	err := func() error {
		for name, value := range map[string]string{"namespace": *namespace, "atespace": *atespace, "base-host": *baseHost, "user-header": *userHeader, "server-password": *password} {
			if value == "" {
				return fmt.Errorf("-%s is required", name)
			}
		}
		files, err := loadUI(os.DirFS(*ui))
		if err != nil {
			return err
		}
		ate, err := dialAPI(*api, *apiToken, *apiCA)
		if err != nil {
			return err
		}
		config, err := rest.InClusterConfig()
		if err != nil {
			return err
		}
		config.QPS, config.Burst = 50, 100
		client, err := dynamic.NewForConfig(config)
		if err != nil {
			return err
		}
		g := &taskGate{
			records: newTaskRecords(client.Resource(agentTasks).Namespace(*namespace)),
			ate:     ate, router: limited(routerTransport(*router, *routerCert, *routerCA)), routerAddr: *router, atespace: *atespace, baseHost: *baseHost,
			userHeader: *userHeader, password: *password, ui: files, woke: map[string]time.Time{},
		}
		go g.records.run(context.Background())
		failed := make(chan error)
		for addr, h := range map[string]http.HandlerFunc{":8080": g.web, ":8081": g.bundle, ":8082": g.probe} {
			srv := &http.Server{Addr: addr, Handler: h, ReadHeaderTimeout: 10 * time.Second, IdleTimeout: 2 * time.Minute}
			go func() { failed <- srv.ListenAndServe() }()
		}
		slog.Info("serving", "atespace", *atespace, "base-host", *baseHost, "ui files", len(files))
		return <-failed
	}()
	slog.Error("task gate", "err", err)
	os.Exit(1)
}

// limited sets the limits for a hostile actor, which can answer never or with endless headers.
func limited(t *http.Transport) *http.Transport {
	t.ResponseHeaderTimeout = 2 * time.Minute // a suspended actor needs time to wake
	t.MaxResponseHeaderBytes = 64 << 10
	t.DisableCompression = true
	return t
}

// refusal is an answer of the gate itself.
type refusal struct {
	code   int
	reason string
}

func (e refusal) Error() string { return e.reason }

func refuse(w http.ResponseWriter, id string, err error) {
	r := refusal{http.StatusServiceUnavailable, err.Error()}
	if !errors.As(err, &r) && errors.Is(err, errNoTask) {
		r.code = http.StatusNotFound
	}
	slog.Info("refused", "task", id, "code", r.code, "reason", r.reason)
	http.Error(w, http.StatusText(r.code), r.code)
}

// web serves the web address of the tasks (port 8080).
func (g *taskGate) web(w http.ResponseWriter, r *http.Request) {
	id, host, _ := strings.Cut(r.Host, ".")
	if host != g.baseHost || !taskID.MatchString(id) {
		refuse(w, "", refusal{http.StatusNotFound, "unknown host"})
		return
	}
	t, err := g.records.find(id)
	if err != nil {
		refuse(w, id, err)
		return
	}
	if user := r.Header.Values(g.userHeader); len(user) != 1 || user[0] != t.user {
		refuse(w, id, refusal{http.StatusForbidden, "not the user of the task"})
		return
	}
	// The browser must not show an answer of the gate or of the actor to another origin.
	w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
	path := rawPath(r)
	if !strings.HasPrefix(path, "/api/") {
		if path == "/" && r.Method == http.MethodGet {
			g.wake(id)
		}
		g.ui.ServeHTTP(w, r)
		return
	}
	if !allowedAPI(r.Method, path) {
		refuse(w, id, refusal{http.StatusNotFound, "not a request of a session: " + r.Method + " " + path})
		return
	}
	if err := g.fromOwnPage(r, "https://"+r.Host); err != nil {
		refuse(w, id, err)
		return
	}
	mayWake := !(r.Method == http.MethodGet && backgroundRequests[path]) || g.waking(id)
	asleep, err := g.checkActor(r.Context(), t, mayWake)
	if err != nil {
		refuse(w, id, err)
		return
	}
	// A request to a running actor must not open the wake window: a busy tab would then wake the actor after a suspend.
	if asleep {
		g.wake(id)
	}
	g.forward(w, r, t, r.RequestURI, http.MaxBytesReader(w, r.Body, maxUpload), browserAnswer(w))
}

// fromOwnPage refuses a request that a script of the page of this task did not make. The login cookie is valid for
// every task of a user, so the browser sends it with a request from the page of another task too.
func (g *taskGate) fromOwnPage(r *http.Request, origin string) error {
	h := r.Header
	if r.Method != http.MethodGet || len(h.Values("Origin")) > 0 {
		if o := h.Values("Origin"); len(o) != 1 || o[0] != origin {
			return refusal{http.StatusForbidden, "another origin"}
		}
	}
	if h.Get("Sec-Fetch-Site") != "same-origin" {
		return refusal{http.StatusForbidden, "not from the page of the task"}
	}
	// Any other destination, such as a document, a frame, a script or a worker, gives the content of the actor a use
	// beyond data.
	if d := h.Get("Sec-Fetch-Dest"); d != "empty" && d != "image" {
		return refusal{http.StatusForbidden, "the answer of an actor is data only"}
	}
	if len(h.Values("Service-Worker")) > 0 {
		return refusal{http.StatusForbidden, "a service worker from an actor"}
	}
	// No request of a session needs a WebSocket.
	if len(h.Values("Upgrade")) > 0 {
		return refusal{http.StatusForbidden, "a WebSocket"}
	}
	return nil
}

func (g *taskGate) wake(id string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	for other, at := range g.woke {
		if time.Since(at) > wakeWindow {
			delete(g.woke, other)
		}
	}
	g.woke[id] = time.Now()
}

// awake closes the wake window: a tab must not wake the actor again if it is suspended now.
func (g *taskGate) awake(id string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	delete(g.woke, id)
}

func (g *taskGate) waking(id string) bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	at, ok := g.woke[id]
	return ok && time.Since(at) <= wakeWindow
}

// checkActor verifies that the actor is the one of the record. The router wakes a suspended actor on any request, so
// a request may go there only when the actor runs or when mayWake is true.
func (g *taskGate) checkActor(ctx context.Context, t task, mayWake bool) (asleep bool, err error) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	a, err := g.ate.GetActor(ctx, &ateapi.GetActorRequest{Actor: &ateapi.ObjectRef{Atespace: g.atespace, Name: t.actor}})
	if err != nil {
		return false, fmt.Errorf("the state of the actor is unknown: %w", err)
	}
	if a.GetMetadata().GetUid() != t.actorUID {
		return false, refusal{http.StatusNotFound, "the actor is not the one of the record"}
	}
	switch state := a.GetStatus().GetState(); state {
	case ateapi.ActorState_ACTOR_STATE_RUNNING:
		g.awake(t.id)
		return false, nil
	case ateapi.ActorState_ACTOR_STATE_RESUMING:
		return false, nil
	case ateapi.ActorState_ACTOR_STATE_SUSPENDING, ateapi.ActorState_ACTOR_STATE_SUSPENDED:
		if !mayWake {
			return true, fmt.Errorf("the actor is suspended")
		}
		return true, g.records.confirm(ctx, t)
	default:
		return false, fmt.Errorf("the actor is %s", state)
	}
}

// The headers of the browser that OpenCode needs. The gate sets every other header itself.
var forwardedHeaders = []string{"Accept", "Content-Type", "Range", "Last-Event-ID"}

// forward sends one request to the actor of t and hands the answer to answer. It ends the request when t closes.
// It is not a httputil.ReverseProxy, because that passes on the 1xx answers and the trailers of a hostile actor.
func (g *taskGate) forward(w http.ResponseWriter, r *http.Request, t task, uri string, body io.ReadCloser, answer func(*http.Response) error) {
	ctx, cancel := context.WithCancel(r.Context())
	defer cancel()
	go g.cutWhenClosed(ctx, cancel, http.NewResponseController(w), t)

	u, err := url.ParseRequestURI(uri)
	if err != nil {
		refuse(w, t.id, refusal{http.StatusBadRequest, "bad URI"})
		return
	}
	u.Scheme, u.Host = "https", g.routerAddr
	out, err := http.NewRequestWithContext(ctx, r.Method, u.String(), nil)
	if err != nil {
		refuse(w, t.id, refusal{http.StatusBadRequest, "bad request"})
		return
	}
	if body != nil && r.ContentLength != 0 {
		out.Body, out.ContentLength = body, r.ContentLength
	}
	for _, name := range forwardedHeaders {
		if v := r.Header.Get(name); v != "" {
			out.Header.Set(name, v)
		}
	}
	out.Host = t.id + "." + g.baseHost
	out.Header.Set("User-Agent", "task-gate")
	out.Header.Set("ate-target-actor", g.atespace+"/"+t.actor)
	out.SetBasicAuth("opencode", g.password)

	in, err := g.router.RoundTrip(out)
	if err != nil {
		if errors.As(err, new(*http.MaxBytesError)) {
			err = refusal{http.StatusRequestEntityTooLarge, "the request is too large"}
		} else {
			err = refusal{http.StatusBadGateway, err.Error()}
		}
		refuse(w, t.id, err)
		return
	}
	defer in.Body.Close()
	if err := answer(in); err != nil {
		if errors.As(err, new(refusal)) {
			refuse(w, t.id, err)
			return
		}
		// The status is out already. An aborted connection is the only way to say that the answer is not complete.
		slog.Info("cut", "task", t.id, "reason", err)
		panic(http.ErrAbortHandler)
	}
}

// cutWhenClosed ends an open request, such as the event stream, when the task closes or expires, or when the gate can
// no longer tell.
func (g *taskGate) cutWhenClosed(ctx context.Context, cancel context.CancelFunc, client *http.ResponseController, t task) {
	tick := time.NewTicker(recheck)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
			if now, err := g.records.find(t.id); err != nil || now != t {
				cancel()
				// A client that does not read blocks a write, and a cancelled context does not end that.
				_ = client.SetWriteDeadline(time.Now())
				_ = client.SetReadDeadline(time.Now())
				return
			}
		}
	}
}

// Types that a browser shows as data. Any other answer of an actor, HTML and SVG included, is bytes.
var dataTypes = regexp.MustCompile(`^(application/json|text/event-stream|text/plain|image/(png|jpeg|gif|webp))( *;.*)?$`)

func safeType(contentType string) string {
	if dataTypes.MatchString(contentType) {
		return contentType
	}
	return "application/octet-stream"
}

// A redirect could send the page to another host, and a 1xx answer is a protocol change that nobody asked for.
func okStatus(code int) error {
	if code < 200 || code >= 300 && code < 400 || code > 599 {
		return refusal{http.StatusBadGateway, fmt.Sprintf("the actor answered %d", code)}
	}
	return nil
}

func browserAnswer(w http.ResponseWriter) func(*http.Response) error {
	return func(in *http.Response) error {
		if err := okStatus(in.StatusCode); err != nil {
			return err
		}
		h := w.Header()
		for _, name := range []string{"Content-Length", "Content-Range", "Accept-Ranges", "Retry-After"} {
			if v := in.Header.Get(name); v != "" {
				h.Set(name, v)
			}
		}
		h.Set("Content-Type", safeType(in.Header.Get("Content-Type")))
		h.Set("Content-Security-Policy", "sandbox; default-src 'none'")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Cache-Control", "no-store")
		w.WriteHeader(in.StatusCode)
		return copyAndFlush(w, in.Body)
	}
}

func copyAndFlush(w http.ResponseWriter, from io.Reader) error {
	client := http.NewResponseController(w)
	buffer := make([]byte, 32<<10)
	for {
		n, err := from.Read(buffer)
		if n > 0 {
			if _, err := w.Write(buffer[:n]); err != nil {
				return err
			}
			if err := client.Flush(); err != nil {
				return err
			}
		}
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
	}
}

var bundlePath = regexp.MustCompile(`^/tasks/(t[0-9a-f]{12})/bundle$`)

// bundle serves one file of an open task to the publisher (port 8081).
func (g *taskGate) bundle(w http.ResponseWriter, r *http.Request) {
	match := bundlePath.FindStringSubmatch(r.RequestURI)
	if match == nil || r.Method != http.MethodGet {
		refuse(w, "", refusal{http.StatusNotFound, "not a bundle request"})
		return
	}
	r = plainRequest(r)
	ctx, cancel := context.WithTimeout(r.Context(), bundleTimeout)
	defer cancel()
	r = r.WithContext(ctx)
	t, err := g.records.find(match[1])
	if err == nil {
		err = g.records.confirm(ctx, t)
	}
	if err == nil {
		_, err = g.checkActor(ctx, t, true)
	}
	if err != nil {
		refuse(w, match[1], err)
		return
	}
	g.forward(w, r, t, "/api/fs/read/.task/bundle", nil, limitedAnswer(w, "application/octet-stream", maxBundle))
}

var probeRequests = []string{"/api/session/active", "/api/session?limit=1"}

// probe answers whether a running actor is busy (port 8082). It never wakes one.
func (g *taskGate) probe(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet || !slices.Contains(probeRequests, r.RequestURI) {
		refuse(w, "", refusal{http.StatusNotFound, "not a probe request"})
		return
	}
	target := r.Header.Values("ate-target-actor")
	if len(target) != 1 {
		refuse(w, "", refusal{http.StatusBadRequest, "no single ate-target-actor"})
		return
	}
	actor, ok := strings.CutPrefix(target[0], g.atespace+"/")
	id, _, _ := strings.Cut(actor, "-")
	t, err := g.records.find(id)
	if err == nil && (!ok || actor != t.actor) {
		err = refusal{http.StatusNotFound, "not the actor of an open task"}
	}
	if err == nil {
		_, err = g.checkActor(r.Context(), t, false)
	}
	if err != nil {
		refuse(w, id, err)
		return
	}
	r = plainRequest(r)
	ctx, cancel := context.WithTimeout(r.Context(), probeTimeout)
	defer cancel()
	g.forward(w, r.WithContext(ctx), t, r.RequestURI, nil, limitedAnswer(w, "application/json", 1<<20))
}

// plainRequest drops the headers of a caller that is not a browser: OpenCode needs none of them.
func plainRequest(r *http.Request) *http.Request {
	r = r.Clone(r.Context())
	r.Header = http.Header{}
	return r
}

func limitedAnswer(w http.ResponseWriter, contentType string, limit int64) func(*http.Response) error {
	return func(in *http.Response) error {
		if in.StatusCode == http.StatusNotFound {
			return refusal{http.StatusNotFound, "the actor has no such answer"}
		}
		if in.StatusCode != http.StatusOK || in.ContentLength > limit {
			return refusal{http.StatusBadGateway, fmt.Sprintf("the actor answered %d with %d bytes", in.StatusCode, in.ContentLength)}
		}
		w.Header().Set("Content-Type", contentType)
		w.Header().Set("X-Content-Type-Options", "nosniff")
		if in.ContentLength >= 0 {
			w.Header().Set("Content-Length", fmt.Sprint(in.ContentLength))
		}
		w.WriteHeader(http.StatusOK)
		n, err := io.Copy(w, io.LimitReader(in.Body, limit))
		if err != nil {
			return err
		}
		if n == limit {
			if extra, _ := in.Body.Read(make([]byte, 1)); extra > 0 {
				return fmt.Errorf("the answer is larger than %d bytes", limit)
			}
		}
		return nil
	}
}
