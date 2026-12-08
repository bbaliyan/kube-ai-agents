package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// fakeAte holds the state of each actor by "atespace/name" and counts the lookups.
type fakeAte struct {
	states  map[string]ateapi.ActorState
	err     error
	lookups int
	during  func() // runs inside the lookup
}

func (f *fakeAte) GetActor(_ context.Context, in *ateapi.GetActorRequest, _ ...grpc.CallOption) (*ateapi.Actor, error) {
	f.lookups++
	if f.during != nil {
		f.during()
	}
	if f.err != nil {
		return nil, f.err
	}
	state, ok := f.states[in.GetActor().GetAtespace()+"/"+in.GetActor().GetName()]
	if !ok {
		return nil, status.Error(codes.NotFound, "no actor")
	}
	return &ateapi.Actor{Status: &ateapi.ActorStatus{State: state}}, nil
}

type testGate struct {
	*gate
	ate       *fakeAte
	forwarded int
	clock     time.Time
}

func newTestGate(states map[string]ateapi.ActorState) *testGate {
	t := &testGate{ate: &fakeAte{states: states}, clock: time.Unix(0, 0)}
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { t.forwarded++ })
	t.gate = newGate(next, t.ate, []string{"GET /api/event", "GET /api/info"}, 5*time.Second)
	t.gate.now = func() time.Time { return t.clock }
	return t
}

func (t *testGate) send(method, path, actor string) int {
	r := httptest.NewRequest(method, path, nil)
	if actor != "" {
		r.Header.Set("ate-target-actor", actor)
	}
	w := httptest.NewRecorder()
	t.ServeHTTP(w, r)
	return w.Code
}

const (
	suspended = ateapi.ActorState_ACTOR_STATE_SUSPENDED
	running   = ateapi.ActorState_ACTOR_STATE_RUNNING
)

func TestHeldRequestsToSuspendedActorAreAnswered(t *testing.T) {
	for _, state := range []ateapi.ActorState{suspended, ateapi.ActorState_ACTOR_STATE_SUSPENDING} {
		g := newTestGate(map[string]ateapi.ActorState{"dev/alice": state})
		for _, path := range []string{"/api/event", "/api/info"} {
			if code := g.send("GET", path, "dev/alice"); code != http.StatusServiceUnavailable {
				t.Errorf("%v GET %s: got %d, want 503", state, path, code)
			}
		}
		if g.forwarded != 0 {
			t.Errorf("%v: %d requests forwarded, want 0", state, g.forwarded)
		}
	}
}

func TestOtherRequestsAreForwarded(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": suspended, "dev/bob": running})
	sends := []struct{ method, path, actor string }{
		{"GET", "/", "dev/alice"},
		{"POST", "/api/session/s1/prompt", "dev/alice"},
		{"POST", "/api/info", "dev/alice"},
		{"GET", "/api/event", "dev/bob"},
		{"GET", "/api/info", "dev/bob"},
		{"GET", "/api/event", ""},
	}
	for _, s := range sends {
		if code := g.send(s.method, s.path, s.actor); code != http.StatusOK {
			t.Errorf("%s %s to %q: got %d, want 200", s.method, s.path, s.actor, code)
		}
	}
	if g.forwarded != len(sends) {
		t.Errorf("forwarded %d, want %d", g.forwarded, len(sends))
	}
}

func TestUnknownActorIsForwarded(t *testing.T) {
	g := newTestGate(nil)
	g.send("GET", "/api/event", "dev/nobody")
	g.send("GET", "/api/event", "no-atespace")
	g.ate.err = errors.New("api down")
	g.send("GET", "/api/event", "dev/alice")
	if g.forwarded != 3 {
		t.Errorf("forwarded %d, want 3", g.forwarded)
	}
}

func TestSuspendedStateIsCachedUntilItExpires(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": suspended})
	g.send("GET", "/api/event", "dev/alice")
	g.send("GET", "/api/info", "dev/alice")
	if g.ate.lookups != 1 {
		t.Fatalf("lookups %d, want 1 within the cache time", g.ate.lookups)
	}
	g.ate.states["dev/alice"] = running
	g.clock = g.clock.Add(5 * time.Second)
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusOK || g.ate.lookups != 2 {
		t.Errorf("after expiry: code %d, lookups %d; want 200 and 2", code, g.ate.lookups)
	}
}

func TestRunningStateIsNotCached(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": running})
	g.send("GET", "/api/info", "dev/alice")
	g.ate.states["dev/alice"] = suspended
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusServiceUnavailable {
		t.Errorf("got %d, want 503 right after the suspend", code)
	}
}

func TestWakingRequestClearsTheCache(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": suspended})
	g.send("GET", "/api/event", "dev/alice")
	g.send("POST", "/api/session/s1/prompt", "dev/alice")
	g.ate.states["dev/alice"] = running
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusOK {
		t.Errorf("got %d, want 200 once a message woke the actor", code)
	}
}

func TestRequestToARunningActorDoesNotStopTheHolding(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": running})
	g.send("POST", "/api/session/s1/prompt", "dev/alice")
	g.ate.states["dev/alice"] = suspended
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusServiceUnavailable {
		t.Errorf("got %d, want 503 right after the suspend", code)
	}
}

func TestRequestWithAFailedLookupStartsAWake(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": suspended})
	g.ate.err = errors.New("api down")
	g.send("GET", "/", "dev/alice")
	g.ate.err = nil
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusOK {
		t.Errorf("got %d, want 200: the request may have woken the actor", code)
	}
}

func TestNothingIsHeldWhileTheActorWakes(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": suspended})
	g.send("POST", "/api/session/s1/prompt", "dev/alice")
	g.clock = g.clock.Add(wakeWindow - time.Second)
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusOK {
		t.Errorf("during the wake: got %d, want 200 although the API still says suspended", code)
	}
	g.clock = g.clock.Add(time.Second)
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusServiceUnavailable {
		t.Errorf("after the wake window: got %d, want 503", code)
	}
}

func TestLookupThatAWakeOverlapsIsNotCached(t *testing.T) {
	g := newTestGate(map[string]ateapi.ActorState{"dev/alice": suspended})
	g.ate.during = func() { g.wake("dev/alice") }
	if code := g.send("GET", "/api/event", "dev/alice"); code != http.StatusOK {
		t.Errorf("got %d, want 200 when a message arrived during the lookup", code)
	}
	if _, cached := g.until["dev/alice"]; cached {
		t.Error("a lookup that a wake overlapped was cached")
	}
}
