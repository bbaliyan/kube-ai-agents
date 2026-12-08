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
	woke  map[string]time.Time // actor -> when a request last woke it
}

// wakeWindow is how long after a waking request nothing is held. The API can still report
// "suspended" while the actor resumes (up to about 15 seconds from a cold worker), and holding the
// UI's reconnect then would delay the reply.
const wakeWindow = 30 * time.Second

func newGate(next http.Handler, ate actorGetter, held []string, ttl time.Duration) *gate {
	g := &gate{next: next, ate: ate, held: map[string]bool{}, ttl: ttl, now: time.Now,
		until: map[string]time.Time{}, woke: map[string]time.Time{}}
	for _, h := range held {
		g.held[h] = true
	}
	return g
}

func (g *gate) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	actor := r.Header.Get("ate-target-actor")
	// Only a request to a sleeping actor wakes it. If requests to a running actor opened the wake
	// window too, the polls of a busy tab would keep it open, and the reconnect after a suspend would pass.
	if actor != "" {
		held := g.held[r.Method+" "+r.URL.Path]
		asleep, err := g.asleep(r.Context(), actor)
		if asleep && held {
			http.Error(w, "the actor is suspended", http.StatusServiceUnavailable)
			return
		}
		// With an unknown state, the request may be the one that wakes the actor.
		if !held && (asleep || err != nil) {
			g.wake(actor)
		}
	}
	g.next.ServeHTTP(w, r)
}

// asleep reports whether the actor is suspended or on its way there. Only that answer is cached:
// a cached "running" would let a reconnect through just after a suspend, and that wakes the actor.
// An error or an unknown actor counts as awake, so the router decides.
func (g *gate) asleep(ctx context.Context, actor string) (bool, error) {
	start := g.now()
	g.mu.Lock()
	waking := start.Before(g.woke[actor].Add(wakeWindow))
	until, cached := g.until[actor]
	g.mu.Unlock()
	if waking {
		return false, nil
	}
	if cached && start.Before(until) {
		return true, nil
	}
	atespace, name, ok := strings.Cut(actor, "/")
	if !ok {
		return false, nil
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	a, err := g.ate.GetActor(ctx, &ateapi.GetActorRequest{Actor: &ateapi.ObjectRef{Atespace: atespace, Name: name}})
	if err != nil {
		slog.Warn("actor state unknown, forwarding", "actor", actor, "err", err)
		return false, err
	}
	switch a.GetStatus().GetState() {
	case ateapi.ActorState_ACTOR_STATE_SUSPENDING, ateapi.ActorState_ACTOR_STATE_SUSPENDED, ateapi.ActorState_ACTOR_STATE_REVERTING:
		g.mu.Lock()
		defer g.mu.Unlock()
		if !g.woke[actor].Before(start) {
			return false, nil // a request woke the actor during the lookup
		}
		g.until[actor] = g.now().Add(g.ttl)
		return true, nil
	}
	return false, nil
}

func (g *gate) wake(actor string) {
	g.mu.Lock()
	g.woke[actor] = g.now()
	delete(g.until, actor)
	g.mu.Unlock()
}
