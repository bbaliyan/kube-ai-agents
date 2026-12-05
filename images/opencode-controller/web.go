package main

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base32"
	"encoding/base64"
	"encoding/json"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/coreos/go-oidc/v3/oidc"
	"golang.org/x/oauth2"
	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/util/retry"
	"sigs.k8s.io/controller-runtime/pkg/client"
)

const (
	authCookie  = "oc_hub"
	loginCookie = "oc_login"
	authTTL     = 12 * time.Hour
	maxInbox    = 20
	maxText     = 64 << 10
)

// web serves the session list at Host and each session at <session>.<Host>. One host per session
// keeps the OpenCode UI unchanged: it loads its assets and API from absolute paths at the root.
type web struct {
	cfg      *Config
	kube     client.Client
	rc       *routerClient
	key      []byte
	verifier *oidc.IDTokenVerifier
	oauth    *oauth2.Config
	now      func() time.Time
	proxy    *httputil.ReverseProxy
}

type actorKey struct{}

func newWeb(cfg *Config, kube client.Client, rc *routerClient, key []byte) *web {
	w := &web{cfg: cfg, kube: kube, rc: rc, key: key, now: time.Now}
	w.proxy = &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			stripOwnCookies(pr.Out)
			pr.Out.Header.Del("Authorization")
			if err := rc.target(pr.Out, pr.In.Context().Value(actorKey{}).(string)); err != nil {
				slog.Error("proxy", "err", err)
			}
		},
		Transport:     rc.http.Transport,
		FlushInterval: -1, // the event stream of OpenCode must not be buffered
	}
	return w
}

func (w *web) ServeHTTP(rw http.ResponseWriter, r *http.Request) {
	if r.URL.Path == "/healthz" {
		rw.WriteHeader(http.StatusNoContent)
		return
	}
	host := r.Host
	if h, _, err := net.SplitHostPort(host); err == nil {
		host = h
	}
	if host == w.cfg.Host {
		w.serveMain(rw, r)
		return
	}
	name, ok := strings.CutSuffix(host, "."+w.cfg.Host)
	if !ok || name == "" || strings.Contains(name, ".") {
		http.NotFound(rw, r)
		return
	}
	w.serveSession(rw, r, name)
}

func (w *web) serveMain(rw http.ResponseWriter, r *http.Request) {
	switch {
	case r.URL.Path == "/login" && r.Method == http.MethodGet:
		w.login(rw, r)
		return
	case r.URL.Path == "/callback" && r.Method == http.MethodGet:
		w.callback(rw, r)
		return
	}
	owner, ok := w.owner(r)
	if !ok {
		http.Redirect(rw, r, "/login", http.StatusFound)
		return
	}
	switch {
	case r.URL.Path == "/" && r.Method == http.MethodGet:
		w.index(rw, r, owner)
	case r.URL.Path == "/sessions" && r.Method == http.MethodPost && w.sameOrigin(r):
		w.create(rw, r, owner)
	case r.URL.Path == "/logout" && r.Method == http.MethodPost && w.sameOrigin(r):
		http.SetCookie(rw, w.cookie(authCookie, "", -1))
		http.Redirect(rw, r, "/", http.StatusSeeOther)
	default:
		http.NotFound(rw, r)
	}
}

// serveSession checks the owner on every path. Only the owner gets through, to the live UI or to the
// sleeping page.
func (w *web) serveSession(rw http.ResponseWriter, r *http.Request, name string) {
	owner, ok := w.owner(r)
	if !ok {
		if navigation(r) {
			next := "https://" + r.Host + r.URL.RequestURI()
			http.Redirect(rw, r, "https://"+w.cfg.Host+"/login?next="+url.QueryEscape(next), http.StatusFound)
			return
		}
		http.Error(rw, "log in first", http.StatusUnauthorized)
		return
	}
	var s Session
	err := w.kube.Get(r.Context(), client.ObjectKey{Namespace: w.cfg.Namespace, Name: name}, &s)
	if err != nil || s.Spec.Owner != owner || !s.DeletionTimestamp.IsZero() {
		// The same answer for a session of another user, so a name reveals nothing.
		http.NotFound(rw, r)
		return
	}
	switch {
	case strings.HasPrefix(r.URL.Path, "/_hub/"):
		w.hub(rw, r, &s)
	case s.Status.Phase == phaseRunning:
		w.proxy.ServeHTTP(rw, r.WithContext(context.WithValue(r.Context(), actorKey{}, s.Name)))
	case navigation(r):
		w.sleeping(rw, r, &s)
	default:
		// The UI reconnects by itself. Such a request never wakes the actor, so an open tab costs nothing.
		rw.Header().Set("Retry-After", "15")
		http.Error(rw, "the session sleeps", http.StatusServiceUnavailable)
	}
}

func (w *web) hub(rw http.ResponseWriter, r *http.Request, s *Session) {
	if r.Method == http.MethodGet && r.URL.Path == "/_hub/status" {
		rw.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(rw).Encode(map[string]any{"phase": s.Status.Phase, "inbox": len(s.Status.Inbox)})
		return
	}
	if r.Method != http.MethodPost || !w.sameOrigin(r) {
		http.Error(rw, "forbidden", http.StatusForbidden)
		return
	}
	r.Body = http.MaxBytesReader(rw, r.Body, maxText)
	item := InboxItem{ID: messageID(), SessionID: r.FormValue("session")}
	switch r.URL.Path {
	case "/_hub/message":
		item.Text = strings.TrimSpace(r.FormValue("text"))
		if item.Text == "" {
			http.Error(rw, "the message is empty", http.StatusBadRequest)
			return
		}
	case "/_hub/permission":
		item.PermissionID, item.Decision = r.FormValue("permission"), r.FormValue("decision")
		if item.PermissionID == "" || !slices.Contains([]string{"once", "always", "reject"}, item.Decision) {
			http.Error(rw, "a permission and a decision of once, always or reject are needed", http.StatusBadRequest)
			return
		}
	case "/_hub/wake":
	default:
		http.NotFound(rw, r)
		return
	}
	if err := w.enqueue(r.Context(), s.Name, item); err != nil {
		http.Error(rw, err.Error(), http.StatusTooManyRequests)
		return
	}
	http.Redirect(rw, r, "/", http.StatusSeeOther)
}

var errInboxFull = errors.New("too many messages wait for the session")

func (w *web) enqueue(ctx context.Context, name string, item InboxItem) error {
	return retry.RetryOnConflict(retry.DefaultRetry, func() error {
		var s Session
		if err := w.kube.Get(ctx, client.ObjectKey{Namespace: w.cfg.Namespace, Name: name}, &s); err != nil {
			return err
		}
		if len(s.Status.Inbox) >= maxInbox {
			return errInboxFull
		}
		s.Status.Inbox = append(s.Status.Inbox, item)
		return w.kube.Status().Update(ctx, &s)
	})
}

func (w *web) sleeping(rw http.ResponseWriter, r *http.Request, s *Session) {
	var t Transcript
	var cm corev1.ConfigMap
	if err := w.kube.Get(r.Context(), client.ObjectKey{Namespace: s.Namespace, Name: transcriptName(s.Name)}, &cm); err == nil {
		_ = json.Unmarshal([]byte(cm.Data[transcriptKey]), &t)
	} else if !apierrors.IsNotFound(err) {
		slog.Error("read transcript", "session", s.Name, "err", err)
	}
	target := s.Status.OpenCodeSession
	if len(t.Sessions) > 0 {
		target = t.Sessions[0].ID
	}
	render(rw, sleepingPage, map[string]any{
		"Session": s, "Transcript": t, "Target": target,
		"Waking": len(s.Status.Inbox) > 0 || s.Status.Phase == phaseStarting || s.Status.Phase == phaseQueued,
	})
}

func (w *web) index(rw http.ResponseWriter, r *http.Request, owner string) {
	var list SessionList
	if err := w.kube.List(r.Context(), &list, client.InNamespace(w.cfg.Namespace)); err != nil {
		http.Error(rw, "list sessions: "+err.Error(), http.StatusInternalServerError)
		return
	}
	var mine []Session
	for _, s := range list.Items {
		if s.Spec.Owner == owner {
			mine = append(mine, s)
		}
	}
	render(rw, indexPage, map[string]any{"Owner": owner, "UserKey": userKey(owner), "Sessions": mine, "Profiles": w.cfg.Profiles, "Host": w.cfg.Host})
}

func (w *web) create(rw http.ResponseWriter, r *http.Request, owner string) {
	p := w.cfg.profile(r.FormValue("profile"))
	if p == nil {
		http.Error(rw, "unknown profile", http.StatusBadRequest)
		return
	}
	var list SessionList
	if err := w.kube.List(r.Context(), &list, client.InNamespace(w.cfg.Namespace)); err != nil {
		http.Error(rw, err.Error(), http.StatusInternalServerError)
		return
	}
	queued := 0
	for _, s := range list.Items {
		if s.Status.Phase == "" || s.Status.Phase == phaseQueued {
			queued++
		}
	}
	if queued >= w.cfg.Pool.QueueLength {
		http.Error(rw, "the queue is full; try again later", http.StatusServiceUnavailable)
		return
	}
	s := &Session{
		ObjectMeta: metav1.ObjectMeta{GenerateName: "s-", Namespace: w.cfg.Namespace, Finalizers: []string{actorFinalizer}},
		Spec:       SessionSpec{Owner: owner, Profile: p.Name, Connectors: p.Connectors},
	}
	if err := w.kube.Create(r.Context(), s); err != nil {
		http.Error(rw, err.Error(), http.StatusInternalServerError)
		return
	}
	http.Redirect(rw, r, "https://"+s.Name+"."+w.cfg.Host+"/", http.StatusSeeOther)
}

func (w *web) login(rw http.ResponseWriter, r *http.Request) {
	next := r.URL.Query().Get("next")
	if !w.safeNext(next) {
		next = "/"
	}
	state, nonce := randomString(), randomString()
	http.SetCookie(rw, w.cookie(loginCookie, w.sign(state+"\n"+nonce+"\n"+next, w.now().Add(10*time.Minute)), 600))
	http.Redirect(rw, r, w.oauth.AuthCodeURL(state, oidc.Nonce(nonce)), http.StatusFound)
}

func (w *web) callback(rw http.ResponseWriter, r *http.Request) {
	c, err := r.Cookie(loginCookie)
	if err != nil {
		http.Error(rw, "the login expired; start again", http.StatusBadRequest)
		return
	}
	payload, ok := w.verify(c.Value)
	parts := strings.SplitN(payload, "\n", 3)
	if !ok || len(parts) != 3 || r.URL.Query().Get("state") != parts[0] {
		http.Error(rw, "the login state does not match", http.StatusBadRequest)
		return
	}
	token, err := w.oauth.Exchange(r.Context(), r.URL.Query().Get("code"))
	if err != nil {
		http.Error(rw, "the code exchange failed", http.StatusUnauthorized)
		return
	}
	raw, _ := token.Extra("id_token").(string)
	idToken, err := w.verifier.Verify(r.Context(), raw)
	if err != nil || idToken.Nonce != parts[1] {
		http.Error(rw, "the ID token is not valid", http.StatusUnauthorized)
		return
	}
	var claims map[string]any
	if err := idToken.Claims(&claims); err != nil {
		http.Error(rw, "the ID token has no claims", http.StatusUnauthorized)
		return
	}
	owner, _ := claims[w.cfg.OIDC.OwnerClaim].(string)
	if owner == "" {
		http.Error(rw, "the ID token has no claim "+w.cfg.OIDC.OwnerClaim, http.StatusForbidden)
		return
	}
	http.SetCookie(rw, w.cookie(loginCookie, "", -1))
	http.SetCookie(rw, w.cookie(authCookie, w.sign(owner, w.now().Add(authTTL)), int(authTTL.Seconds())))
	http.Redirect(rw, r, parts[2], http.StatusFound)
}

// safeNext allows a path on this host or a URL of a session host, so the login is no open redirect.
func (w *web) safeNext(next string) bool {
	if strings.HasPrefix(next, "/") && !strings.HasPrefix(next, "//") {
		return true
	}
	u, err := url.Parse(next)
	if err != nil || u.Scheme != "https" || u.User != nil {
		return false
	}
	name, ok := strings.CutSuffix(u.Hostname(), "."+w.cfg.Host)
	return ok && name != "" && !strings.Contains(name, ".") && u.Port() == ""
}

// sameOrigin refuses a form posted from another site or from the UI of another session.
func (w *web) sameOrigin(r *http.Request) bool {
	return r.Header.Get("Origin") == "https://"+r.Host
}

func (w *web) owner(r *http.Request) (string, bool) {
	c, err := r.Cookie(authCookie)
	if err != nil {
		return "", false
	}
	return w.verify(c.Value)
}

// sign returns payload.expiry.mac, so the cookie needs no store on the server.
func (w *web) sign(payload string, expiry time.Time) string {
	body := base64.RawURLEncoding.EncodeToString([]byte(payload)) + "." + strconv.FormatInt(expiry.Unix(), 10)
	return body + "." + w.mac(body)
}

func (w *web) verify(value string) (string, bool) {
	i := strings.LastIndex(value, ".")
	if i < 0 || !hmac.Equal([]byte(value[i+1:]), []byte(w.mac(value[:i]))) {
		return "", false
	}
	encoded, expiry, _ := strings.Cut(value[:i], ".")
	unix, err := strconv.ParseInt(expiry, 10, 64)
	if err != nil || w.now().Unix() > unix {
		return "", false
	}
	payload, err := base64.RawURLEncoding.DecodeString(encoded)
	return string(payload), err == nil
}

func (w *web) mac(body string) string {
	m := hmac.New(sha256.New, w.key)
	m.Write([]byte(body))
	return base64.RawURLEncoding.EncodeToString(m.Sum(nil))
}

// cookie is sent to Host and to every session host below it. JavaScript cannot read it.
func (w *web) cookie(name, value string, maxAge int) *http.Cookie {
	return &http.Cookie{Name: name, Value: value, Domain: w.cfg.Host, Path: "/", MaxAge: maxAge,
		HttpOnly: true, Secure: true, SameSite: http.SameSiteLaxMode}
}

// stripOwnCookies keeps the login of the controller away from the actor.
func stripOwnCookies(r *http.Request) {
	cookies := r.Cookies()
	r.Header.Del("Cookie")
	for _, c := range cookies {
		if c.Name != authCookie && c.Name != loginCookie {
			r.AddCookie(c)
		}
	}
}

func navigation(r *http.Request) bool {
	return r.Method == http.MethodGet &&
		(r.Header.Get("Sec-Fetch-Mode") == "navigate" || strings.Contains(r.Header.Get("Accept"), "text/html"))
}

func randomString() string {
	b := make([]byte, 18)
	_, _ = rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

// messageID follows the ID pattern of OpenCode messages (^msg_).
func messageID() string {
	b := make([]byte, 13)
	_, _ = rand.Read(b)
	return "msg_" + strings.ToLower(strings.TrimRight(base32.StdEncoding.EncodeToString(b), "="))
}
