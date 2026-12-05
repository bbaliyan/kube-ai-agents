package main

import (
	"context"
	"log/slog"
	"net/http"
	"strings"
	"sync"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/grpc"
)

// actorGetter is the part of the Agent Substrate control API that the gate calls.
// ateapi.ControlClient satisfies it.
type actorGetter interface {
	GetActor(ctx context.Context, in *ateapi.GetActorRequest, opts ...grpc.CallOption) (*ateapi.Actor, error)
}

// gate answers the held requests of a sleeping actor itself and forwards everything else.
type gate struct {
	next  http.Handler
	ate   actorGetter
	held  map[string]bool // "METHOD /path"
	ttl   time.Duration
	now   func() time.Time
	mu    sync.Mutex
	until map[string]time.Time // actor -> when its "asleep" answer expires
}

func newGate(next http.Handler, ate actorGetter, held []string, ttl time.Duration) *gate {
	g := &gate{next: next, ate: ate, held: map[string]bool{}, ttl: ttl, now: time.Now, until: map[string]time.Time{}}
	for _, h := range held {
		g.held[h] = true
	}
	return g
}

func (g *gate) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	actor := r.Header.Get("ate-target-actor")
	if actor != "" && g.held[r.Method+" "+r.URL.Path] && g.asleep(r.Context(), actor) {
		http.Error(w, "the actor is suspended", http.StatusServiceUnavailable)
		return
	}
	if actor != "" && !g.held[r.Method+" "+r.URL.Path] {
		// This request wakes the actor, so the next held request must look again.
		g.forget(actor)
	}
	g.next.ServeHTTP(w, r)
}

// asleep reports whether the actor is suspended or on its way there. Only that answer is cached:
// a cached "running" would let a reconnect through just after a suspend, and that wakes the actor.
// An error or an unknown actor counts as awake, so the router decides.
func (g *gate) asleep(ctx context.Context, actor string) bool {
	g.mu.Lock()
	until, ok := g.until[actor]
	g.mu.Unlock()
	if ok && g.now().Before(until) {
		return true
	}
	atespace, name, ok := strings.Cut(actor, "/")
	if !ok {
		return false
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	a, err := g.ate.GetActor(ctx, &ateapi.GetActorRequest{Actor: &ateapi.ObjectRef{Atespace: atespace, Name: name}})
	if err != nil {
		slog.Warn("actor state unknown, forwarding", "actor", actor, "err", err)
		g.forget(actor)
		return false
	}
	switch a.GetStatus().GetState() {
	case ateapi.ActorState_ACTOR_STATE_SUSPENDING, ateapi.ActorState_ACTOR_STATE_SUSPENDED, ateapi.ActorState_ACTOR_STATE_REVERTING:
		g.mu.Lock()
		g.until[actor] = g.now().Add(g.ttl)
		g.mu.Unlock()
		return true
	}
	g.forget(actor)
	return false
}

func (g *gate) forget(actor string) {
	g.mu.Lock()
	delete(g.until, actor)
	g.mu.Unlock()
}
