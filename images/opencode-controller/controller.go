package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"sort"
	"sync/atomic"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"golang.org/x/sync/errgroup"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/equality"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/controller/controllerutil"
)

const (
	tickInterval       = 5 * time.Second
	callTimeout        = 30 * time.Second
	transcriptKey      = "transcript.json"
	maxTranscriptBytes = 512 << 10
	transcriptSessions = 5
	transcriptMessages = 200
)

// controller runs the reconcile loop of the demo claude-code-multiplex: one pass over all sessions,
// so the pool and the queue are decided with the whole picture.
type controller struct {
	cfg  *Config
	kube client.Client
	ate  ateAPI
	oc   openCode
	now  func() time.Time
}

// Transcript is what the sleeping page shows: the newest OpenCode sessions and the waiting prompts.
type Transcript struct {
	SavedAt     time.Time           `json:"savedAt"`
	Sessions    []TranscriptSession `json:"sessions"`
	Permissions []Permission        `json:"permissions"`
}

type TranscriptSession struct {
	ID       string `json:"id"`
	Title    string `json:"title"`
	Messages []Line `json:"messages"`
}

func (c *controller) run(ctx context.Context) error {
	t := time.NewTicker(tickInterval)
	defer t.Stop()
	for {
		if err := c.tick(ctx); err != nil {
			slog.Error("reconcile", "err", err)
		}
		select {
		case <-ctx.Done():
			return nil
		case <-t.C:
		}
	}
}

func (c *controller) tick(ctx context.Context) error {
	var list SessionList
	if err := c.kube.List(ctx, &list, client.InNamespace(c.cfg.Namespace)); err != nil {
		return err
	}
	resp, err := c.ate.ListActors(ctx, &ateapi.ListActorsRequest{Atespace: c.cfg.Substrate.Atespace})
	if err != nil {
		return fmt.Errorf("list actors: %w", err)
	}
	states := map[string]ateapi.ActorState{}
	var occupied atomic.Int64
	for _, a := range resp.GetActors() {
		st := a.GetStatus().GetState()
		states[a.GetMetadata().GetName()] = st
		switch st {
		case ateapi.ActorState_ACTOR_STATE_RESUMING, ateapi.ActorState_ACTOR_STATE_RUNNING, ateapi.ActorState_ACTOR_STATE_SUSPENDING:
			occupied.Add(1)
		}
	}

	var waiting []*Session
	running := new(errgroup.Group)
	running.SetLimit(16)
	for i := range list.Items {
		s := &list.Items[i]
		state, exists := states[s.Name]
		if !s.DeletionTimestamp.IsZero() {
			c.remove(ctx, s, exists)
			continue
		}
		if !controllerutil.ContainsFinalizer(s, actorFinalizer) {
			controllerutil.AddFinalizer(s, actorFinalizer)
			if err := c.kube.Update(ctx, s); err != nil {
				slog.Error("add finalizer", "session", s.Name, "err", err)
				continue
			}
		}
		before := s.DeepCopy()
		switch {
		case !exists:
			waiting = append(waiting, s)
			continue
		case state == ateapi.ActorState_ACTOR_STATE_RUNNING:
			running.Go(func() error {
				if c.running(ctx, s) {
					occupied.Add(-1)
				}
				c.saveStatus(ctx, before, s)
				return nil
			})
			continue
		case state == ateapi.ActorState_ACTOR_STATE_RESUMING:
			s.Status.Phase = phaseStarting
		case state == ateapi.ActorState_ACTOR_STATE_CRASHED:
			// Upstream returns a crashed actor to its last durable snapshot.
			if _, err := c.ate.RevertActor(ctx, &ateapi.RevertActorRequest{Actor: c.ref(s)}); err != nil {
				s.Status.Message = "revert of the crashed actor failed: " + err.Error()
			}
			s.Status.Phase = phaseSuspended
		default: // suspending, suspended, reverting, deleting
			s.Status.Phase = phaseSuspended
			if len(s.Status.Inbox) > 0 && state == ateapi.ActorState_ACTOR_STATE_SUSPENDED {
				waiting = append(waiting, s)
				continue
			}
		}
		c.saveStatus(ctx, before, s)
	}
	_ = running.Wait()

	now := metav1.NewTime(c.now())
	for _, s := range waiting {
		if s.Status.QueuedAt == nil {
			s.Status.QueuedAt = &now
		}
	}
	sort.SliceStable(waiting, func(i, j int) bool { return waiting[i].Status.QueuedAt.Before(waiting[j].Status.QueuedAt) })
	for _, s := range waiting {
		before := s.DeepCopy()
		before.Status.QueuedAt = nil // a fresh queue time must be saved
		_, exists := states[s.Name]
		if occupied.Load() >= int64(c.cfg.Pool.Size) {
			s.Status.Phase = phaseQueued
		} else if c.start(ctx, s, exists) {
			occupied.Add(1)
		}
		c.saveStatus(ctx, before, s)
	}
	return nil
}

// running handles a running actor: it posts the inbox, records activity, and suspends the actor when
// it has been idle for idleMinutes. It reports whether the actor was suspended.
func (c *controller) running(ctx context.Context, s *Session) bool {
	ctx, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	now := metav1.NewTime(c.now())
	active, err := c.oc.Active(ctx, s.Name)
	if err != nil {
		// OpenCode does not answer yet, for example in the seconds after a resume.
		s.Status.Phase = phaseStarting
		return false
	}
	s.Status.Phase, s.Status.Message = phaseRunning, ""
	if s.Status.OpenCodeSession == "" {
		agent := ""
		if p := c.cfg.profile(s.Spec.Profile); p != nil {
			agent = p.Agent
		}
		if id, err := c.oc.CreateSession(ctx, s.Name, s.Name, agent); err == nil {
			s.Status.OpenCodeSession = id
		} else {
			s.Status.Message = "create the OpenCode session: " + err.Error()
		}
	}
	c.applyEgress(ctx, s)
	if c.deliver(ctx, s) {
		s.Status.LastBusy = &now
		return false
	}

	perms, err := c.oc.Permissions(ctx, s.Name)
	if err != nil || busy(active, perms) || s.Status.LastBusy == nil {
		s.Status.LastBusy = &now
		return false
	}
	if now.Sub(s.Status.LastBusy.Time) < time.Duration(c.cfg.IdleMinutes)*time.Minute {
		return false
	}
	if err := c.saveTranscript(ctx, s, perms); err != nil {
		s.Status.Message = "save the transcript: " + err.Error()
		return false
	}
	// A turn can start between the first look and here, so look again just before the suspend.
	if active, err := c.oc.Active(ctx, s.Name); err != nil || busy(active, perms) {
		s.Status.LastBusy = &now
		return false
	}
	if _, err := c.ate.SuspendActor(ctx, &ateapi.SuspendActorRequest{Actor: c.ref(s)}); err != nil {
		s.Status.Message = "suspend: " + err.Error()
		return false
	}
	s.Status.Phase, s.Status.Message = phaseSuspended, ""
	return true
}

// busy reports whether a session runs a turn that does not wait for the answer to a permission prompt.
// A model call or a tool must never be cut by a suspend: the snapshot breaks the open stream.
func busy(active map[string]bool, perms []Permission) bool {
	waiting := map[string]bool{}
	for _, p := range perms {
		waiting[p.SessionID] = true
	}
	for id := range active {
		if !waiting[id] {
			return true
		}
	}
	return false
}

// deliver posts the inbox in order. A prompt keeps its ID, so a retry after a lost answer is not sent
// twice. It reports whether it posted anything.
func (c *controller) deliver(ctx context.Context, s *Session) bool {
	delivered := false
	for len(s.Status.Inbox) > 0 {
		item := s.Status.Inbox[0]
		sessionID := item.SessionID
		if sessionID == "" {
			sessionID = s.Status.OpenCodeSession
		}
		switch {
		case item.Text != "":
			if sessionID == "" {
				return delivered
			}
			if err := c.oc.Prompt(ctx, s.Name, sessionID, item.ID, item.Text); err != nil {
				s.Status.Message = "post the message: " + err.Error()
				return delivered
			}
		case item.PermissionID != "":
			if err := c.oc.ReplyPermission(ctx, s.Name, sessionID, item.PermissionID, item.Decision); err != nil {
				// The prompt can be gone: answered in the UI, or ended with its turn.
				s.Status.Message = "answer the permission prompt: " + err.Error()
			}
		}
		s.Status.Inbox = s.Status.Inbox[1:]
		delivered = true
	}
	return delivered
}

// start creates the actor of a new session, or resumes a sleeping one.
func (c *controller) start(ctx context.Context, s *Session, exists bool) bool {
	ctx, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	s.Status.Message = ""
	if exists {
		if _, err := c.ate.ResumeActor(ctx, &ateapi.ResumeActorRequest{Actor: c.ref(s)}); err != nil {
			s.Status.Message = "resume: " + err.Error()
			return false
		}
	} else {
		actor := &ateapi.Actor{
			Metadata:      &ateapi.ResourceMetadata{Atespace: c.cfg.Substrate.Atespace, Name: s.Name},
			ActorTemplate: &ateapi.ObjectRef{Atespace: c.cfg.Substrate.Atespace, Name: c.cfg.Substrate.Template},
		}
		if len(c.cfg.Substrate.WorkerSelector) > 0 {
			actor.WorkerSelector = &ateapi.Selector{MatchLabels: c.cfg.Substrate.WorkerSelector}
		}
		if _, err := c.ate.CreateActor(ctx, &ateapi.CreateActorRequest{Actor: actor}); err != nil && status.Code(err) != codes.AlreadyExists {
			s.Status.Message = "create the actor: " + err.Error()
			return false
		}
		// The golden snapshot of the template has no policy, so the policy of the session follows the create.
		c.applyEgress(ctx, s)
	}
	now := metav1.NewTime(c.now())
	s.Status.Phase, s.Status.QueuedAt, s.Status.LastBusy = phaseStarting, nil, &now
	return true
}

// applyEgress gives the actor the merged policy when it changed. It reads the policy back and tries
// once more if the read does not show the update.
func (c *controller) applyEgress(ctx context.Context, s *Session) {
	rules, err := desiredEgress(c.cfg, s)
	if err != nil {
		s.Status.Message = err.Error()
		return
	}
	hash := egressHash(rules)
	if hash == s.Status.Egress {
		return
	}
	for attempt := 0; attempt < 2; attempt++ {
		if err = c.putEgress(ctx, c.ref(s), rules); err == nil {
			s.Status.Egress = hash
			return
		}
	}
	s.Status.Message = "apply the egress policy: " + err.Error()
}

func (c *controller) putEgress(ctx context.Context, ref *ateapi.ObjectRef, rules []*ateapi.EgressRule) error {
	current, err := c.ate.GetActorEgressPolicy(ctx, &ateapi.GetActorEgressPolicyRequest{Actor: ref})
	var written *ateapi.EgressPolicy
	switch {
	case status.Code(err) == codes.NotFound:
		written, err = c.ate.CreateActorEgressPolicy(ctx, &ateapi.CreateActorEgressPolicyRequest{Actor: ref, EgressPolicy: &ateapi.EgressPolicy{Rules: rules}})
	case err == nil:
		current.Rules = rules
		written, err = c.ate.UpdateActorEgressPolicy(ctx, &ateapi.UpdateActorEgressPolicyRequest{Actor: ref, EgressPolicy: current})
	}
	if err != nil {
		return err
	}
	read, err := c.ate.GetActorEgressPolicy(ctx, &ateapi.GetActorEgressPolicyRequest{Actor: ref})
	if err != nil {
		return err
	}
	if read.GetMetadata().GetVersion() < written.GetMetadata().GetVersion() || len(read.GetRules()) != len(rules) {
		return fmt.Errorf("the read policy (version %d) does not show the update (version %d)",
			read.GetMetadata().GetVersion(), written.GetMetadata().GetVersion())
	}
	return nil
}

func (c *controller) saveTranscript(ctx context.Context, s *Session, perms []Permission) error {
	sessions, err := c.oc.Sessions(ctx, s.Name, transcriptSessions)
	if err != nil {
		return err
	}
	t := Transcript{SavedAt: c.now().UTC(), Permissions: perms}
	for _, ocs := range sessions {
		lines, err := c.oc.Messages(ctx, s.Name, ocs.ID, transcriptMessages)
		if err != nil {
			return err
		}
		t.Sessions = append(t.Sessions, TranscriptSession{ID: ocs.ID, Title: ocs.Title, Messages: lines})
	}
	data, err := fitTranscript(&t)
	if err != nil {
		return err
	}
	cm := &corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: transcriptName(s.Name), Namespace: s.Namespace}}
	_, err = controllerutil.CreateOrUpdate(ctx, c.kube, cm, func() error {
		cm.Data = map[string]string{transcriptKey: string(data)}
		return controllerutil.SetControllerReference(s, cm, c.kube.Scheme())
	})
	return err
}

// fitTranscript drops the oldest messages of the longest session until the transcript fits in a ConfigMap.
func fitTranscript(t *Transcript) ([]byte, error) {
	for {
		data, err := json.Marshal(t)
		if err != nil || len(data) <= maxTranscriptBytes {
			return data, err
		}
		longest := 0
		for i := range t.Sessions {
			if len(t.Sessions[i].Messages) > len(t.Sessions[longest].Messages) {
				longest = i
			}
		}
		if len(t.Sessions) == 0 || len(t.Sessions[longest].Messages) == 0 {
			return nil, fmt.Errorf("the transcript does not fit in %d bytes", maxTranscriptBytes)
		}
		t.Sessions[longest].Messages = t.Sessions[longest].Messages[1:]
	}
}

func transcriptName(session string) string { return session + "-transcript" }

func (c *controller) remove(ctx context.Context, s *Session, exists bool) {
	if exists {
		_, err := c.ate.DeleteActor(ctx, &ateapi.DeleteActorRequest{Actor: c.ref(s)})
		if err != nil && status.Code(err) != codes.NotFound {
			slog.Error("delete actor", "session", s.Name, "err", err)
			return
		}
	}
	if controllerutil.RemoveFinalizer(s, actorFinalizer) {
		if err := c.kube.Update(ctx, s); err != nil {
			slog.Error("remove finalizer", "session", s.Name, "err", err)
		}
	}
}

func (c *controller) saveStatus(ctx context.Context, before, s *Session) {
	if equality.Semantic.DeepEqual(before.Status, s.Status) {
		return
	}
	// A conflict means the web handler changed the session. The next pass starts from the new version.
	if err := c.kube.Status().Update(ctx, s); err != nil {
		slog.Warn("update status", "session", s.Name, "err", err)
	}
}

func (c *controller) ref(s *Session) *ateapi.ObjectRef {
	return &ateapi.ObjectRef{Atespace: c.cfg.Substrate.Atespace, Name: s.Name}
}
