package main

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	corev1 "k8s.io/api/core/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"
)

const (
	running   = ateapi.ActorState_ACTOR_STATE_RUNNING
	suspended = ateapi.ActorState_ACTOR_STATE_SUSPENDED
)

func TestNewSessionGetsActorThenEgressThenOpenCodeSession(t *testing.T) {
	s := newSession("s-a", "alice", "fix")
	s.Spec.Connectors = []string{"git"}
	h := newHarness(t, s)
	h.oc.down["s-a"] = true

	h.tick()
	if got := h.ate.calls; len(got) != 2 || got[0] != "create s-a" || got[1] != "egress s-a" {
		t.Fatalf("calls = %v, want the create before the egress policy", got)
	}
	if got := h.session("s-a").Status; got.Phase != phaseStarting || got.Egress == "" {
		t.Fatalf("status = %+v, want Starting with the policy applied", got)
	}

	h.oc.down["s-a"] = false
	h.tick()
	if got := h.session("s-a").Status; got.Phase != phaseRunning || got.OpenCodeSession != "ses_1" {
		t.Fatalf("status = %+v, want Running with an OpenCode session", got)
	}
	if h.oc.sessions["s-a"] != "build" {
		t.Fatalf("agent = %q, want the agent of the profile", h.oc.sessions["s-a"])
	}
}

func TestQueueWhenThePoolIsFull(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"), newSession("s-b", "bob", "analysis"))
	h.tick()
	queued := ""
	for _, name := range []string{"s-a", "s-b"} {
		if h.session(name).Status.Phase == phaseQueued {
			queued = name
		}
	}
	if len(h.ate.actors) != 1 || queued == "" {
		t.Fatalf("actors = %d, queued = %q; want one actor and one queued session", len(h.ate.actors), queued)
	}

	// The queued session starts once the running one is suspended.
	h.now = h.now.Add(11 * time.Minute)
	h.tick()
	if h.ate.state(queued) != running {
		t.Fatalf("the queued session %s did not start after a suspend; calls = %v", queued, h.ate.calls)
	}
}

func TestNoSuspendDuringATurn(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", running)
	h.oc.active["s-a"] = map[string]bool{"ses_1": true} // a model call or a tool runs
	for range 5 {
		h.tick()
		h.now = h.now.Add(time.Hour)
	}
	if h.ate.called("suspend s-a") {
		t.Fatal("suspended during a turn")
	}
}

func TestSuspendWhileAPermissionPromptWaits(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", running)
	h.oc.active["s-a"] = map[string]bool{"ses_1": true}
	h.oc.perms["s-a"] = []Permission{{ID: "per_1", SessionID: "ses_1", Action: "edit"}}
	h.tick()
	h.now = h.now.Add(9 * time.Minute)
	h.tick()
	if h.ate.called("suspend s-a") {
		t.Fatal("suspended before idleMinutes")
	}
	h.now = h.now.Add(2 * time.Minute)
	h.tick()
	if !h.ate.called("suspend s-a") {
		t.Fatal("not suspended after idleMinutes while the session waits for a prompt")
	}
	var cm corev1.ConfigMap
	if err := h.kube.Get(context.Background(), client.ObjectKey{Namespace: "agents", Name: "s-a-transcript"}, &cm); err != nil {
		t.Fatalf("no transcript saved before the suspend: %v", err)
	}
	var tr Transcript
	if err := json.Unmarshal([]byte(cm.Data[transcriptKey]), &tr); err != nil || len(tr.Permissions) != 1 || len(tr.Sessions[0].Messages) != 2 {
		t.Fatalf("transcript = %+v, %v; want the messages and the waiting prompt", tr, err)
	}
	if got := h.session("s-a").Status.Phase; got != phaseSuspended {
		t.Fatalf("phase = %s, want Suspended", got)
	}
}

func TestAMessageWakesTheSessionAndIsPostedOnceReady(t *testing.T) {
	s := newSession("s-a", "alice", "analysis")
	h := newHarness(t, s)
	h.ate.set("s-a", suspended)
	h.updateStatus("s-a", func(s *Session) {
		s.Status.OpenCodeSession = "ses_1"
		s.Status.Inbox = []InboxItem{{ID: "msg_1", Text: "continue"}, {ID: "msg_2", PermissionID: "per_1", Decision: "once", SessionID: "ses_9"}}
	})
	h.oc.down["s-a"] = true

	h.tick()
	if !h.ate.called("resume s-a") {
		t.Fatalf("calls = %v, want a resume", h.ate.calls)
	}
	h.tick() // OpenCode does not answer yet: nothing is posted
	if len(h.oc.prompts) != 0 || h.session("s-a").Status.Phase != phaseStarting {
		t.Fatalf("prompts = %v, phase = %s; want nothing posted while Starting", h.oc.prompts, h.session("s-a").Status.Phase)
	}

	h.oc.down["s-a"] = false
	h.tick()
	if len(h.oc.prompts) != 1 || h.oc.prompts[0] != "s-a/ses_1/msg_1/continue" {
		t.Fatalf("prompts = %v, want the message with its ID", h.oc.prompts)
	}
	if len(h.oc.replies) != 1 || h.oc.replies[0] != "s-a/ses_9/per_1/once" {
		t.Fatalf("replies = %v, want the permission reply", h.oc.replies)
	}
	if got := h.session("s-a").Status; len(got.Inbox) != 0 || got.Phase != phaseRunning {
		t.Fatalf("status = %+v, want an empty inbox and Running", got)
	}
}

func TestASleepingSessionWithoutInboxStaysAsleep(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", suspended)
	h.tick()
	if h.ate.called("resume s-a") || h.session("s-a").Status.Phase != phaseSuspended {
		t.Fatalf("calls = %v, want no resume", h.ate.calls)
	}
}

func TestACrashedActorIsReverted(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", ateapi.ActorState_ACTOR_STATE_CRASHED)
	h.tick()
	if !h.ate.called("revert s-a") || h.ate.state("s-a") != suspended {
		t.Fatalf("calls = %v, want RevertActor", h.ate.calls)
	}
}

func TestADeletedSessionDeletesItsActor(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"))
	h.ate.set("s-a", running)
	if err := h.kube.Delete(context.Background(), h.session("s-a")); err != nil {
		t.Fatal(err)
	}
	h.tick()
	if !h.ate.called("delete s-a") {
		t.Fatalf("calls = %v, want DeleteActor", h.ate.calls)
	}
	var list SessionList
	_ = h.kube.List(context.Background(), &list)
	if len(list.Items) != 0 {
		t.Fatal("the finalizer was not removed")
	}
}

func TestAGrantUpdatesTheRunningActor(t *testing.T) {
	h := newHarness(t, newSession("s-a", "alice", "analysis"))
	h.tick()
	h.tick()
	s := h.session("s-a")
	s.Spec.Grants = []Grant{{Host: "api.docs.example.test", Port: 443}}
	if err := h.kube.Update(context.Background(), s); err != nil {
		t.Fatal(err)
	}
	h.tick()
	p := h.ate.policies["s-a"]
	if p.Metadata.Version != 2 || !strings.Contains(p.String(), "api.docs.example.test") {
		t.Fatalf("policy = %v, want the grant in version 2", p)
	}
}
