package main

import (
	"context"
	"errors"
	"slices"
	"sync"
	"testing"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"k8s.io/apimachinery/pkg/runtime"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"
)

// fakeAte is an in-memory ate API: actors with a state, and one egress policy for each actor.
type fakeAte struct {
	mu       sync.Mutex
	actors   map[string]*ateapi.Actor
	policies map[string]*ateapi.EgressPolicy
	calls    []string
	// resumeState is the state that ResumeActor leaves. RUNNING unless a test sets RESUMING.
	resumeState ateapi.ActorState
}

func newFakeAte() *fakeAte {
	return &fakeAte{actors: map[string]*ateapi.Actor{}, policies: map[string]*ateapi.EgressPolicy{},
		resumeState: ateapi.ActorState_ACTOR_STATE_RUNNING}
}

func (f *fakeAte) set(name string, state ateapi.ActorState) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.actors[name] = &ateapi.Actor{Metadata: &ateapi.ResourceMetadata{Name: name}, Status: &ateapi.ActorStatus{State: state}}
}

func (f *fakeAte) state(name string) ateapi.ActorState {
	f.mu.Lock()
	defer f.mu.Unlock()
	if a, ok := f.actors[name]; ok {
		return a.Status.State
	}
	return ateapi.ActorState_ACTOR_STATE_UNSPECIFIED
}

func (f *fakeAte) record(call, name string) {
	f.calls = append(f.calls, call+" "+name)
}

func (f *fakeAte) called(call string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Contains(f.calls, call)
}

func (f *fakeAte) ListActors(_ context.Context, _ *ateapi.ListActorsRequest, _ ...grpc.CallOption) (*ateapi.ListActorsResponse, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := &ateapi.ListActorsResponse{}
	for _, a := range f.actors {
		out.Actors = append(out.Actors, a)
	}
	return out, nil
}

func (f *fakeAte) CreateActor(_ context.Context, in *ateapi.CreateActorRequest, _ ...grpc.CallOption) (*ateapi.Actor, error) {
	name := in.GetActor().GetMetadata().GetName()
	if f.state(name) != ateapi.ActorState_ACTOR_STATE_UNSPECIFIED {
		return nil, status.Error(codes.AlreadyExists, "exists")
	}
	f.set(name, ateapi.ActorState_ACTOR_STATE_RUNNING)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.record("create", name)
	return f.actors[name], nil
}

func (f *fakeAte) ResumeActor(_ context.Context, in *ateapi.ResumeActorRequest, _ ...grpc.CallOption) (*ateapi.ResumeActorResponse, error) {
	f.set(in.GetActor().GetName(), f.resumeState)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.record("resume", in.GetActor().GetName())
	return &ateapi.ResumeActorResponse{}, nil
}

func (f *fakeAte) SuspendActor(_ context.Context, in *ateapi.SuspendActorRequest, _ ...grpc.CallOption) (*ateapi.SuspendActorResponse, error) {
	f.set(in.GetActor().GetName(), ateapi.ActorState_ACTOR_STATE_SUSPENDED)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.record("suspend", in.GetActor().GetName())
	return &ateapi.SuspendActorResponse{}, nil
}

func (f *fakeAte) RevertActor(_ context.Context, in *ateapi.RevertActorRequest, _ ...grpc.CallOption) (*ateapi.RevertActorResponse, error) {
	f.set(in.GetActor().GetName(), ateapi.ActorState_ACTOR_STATE_SUSPENDED)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.record("revert", in.GetActor().GetName())
	return &ateapi.RevertActorResponse{}, nil
}

func (f *fakeAte) DeleteActor(_ context.Context, in *ateapi.DeleteActorRequest, _ ...grpc.CallOption) (*ateapi.Actor, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	delete(f.actors, in.GetActor().GetName())
	f.record("delete", in.GetActor().GetName())
	return &ateapi.Actor{}, nil
}

func (f *fakeAte) GetActorEgressPolicy(_ context.Context, in *ateapi.GetActorEgressPolicyRequest, _ ...grpc.CallOption) (*ateapi.EgressPolicy, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	p, ok := f.policies[in.GetActor().GetName()]
	if !ok {
		return nil, status.Error(codes.NotFound, "no policy")
	}
	return &ateapi.EgressPolicy{Metadata: &ateapi.ResourceMetadata{Version: p.Metadata.Version}, Rules: p.Rules}, nil
}

func (f *fakeAte) CreateActorEgressPolicy(_ context.Context, in *ateapi.CreateActorEgressPolicyRequest, _ ...grpc.CallOption) (*ateapi.EgressPolicy, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	name := in.GetActor().GetName()
	if _, ok := f.actors[name]; !ok {
		return nil, status.Error(codes.FailedPrecondition, "parent Actor does not exist")
	}
	f.policies[name] = &ateapi.EgressPolicy{Metadata: &ateapi.ResourceMetadata{Version: 1}, Rules: in.GetEgressPolicy().GetRules()}
	f.record("egress", name)
	return f.policies[name], nil
}

func (f *fakeAte) UpdateActorEgressPolicy(_ context.Context, in *ateapi.UpdateActorEgressPolicyRequest, _ ...grpc.CallOption) (*ateapi.EgressPolicy, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	name := in.GetActor().GetName()
	p := f.policies[name]
	if in.GetEgressPolicy().GetMetadata().GetVersion() != p.Metadata.Version {
		return nil, status.Error(codes.Aborted, "version mismatch")
	}
	f.policies[name] = &ateapi.EgressPolicy{Metadata: &ateapi.ResourceMetadata{Version: p.Metadata.Version + 1}, Rules: in.GetEgressPolicy().GetRules()}
	f.record("egress", name)
	return f.policies[name], nil
}

// fakeOpenCode stands in for the OpenCode API of each actor.
type fakeOpenCode struct {
	mu       sync.Mutex
	down     map[string]bool
	active   map[string]map[string]bool
	perms    map[string][]Permission
	prompts  []string          // actor/session/id/text
	replies  []string          // actor/session/permission/decision
	sessions map[string]string // actor -> agent of the created session
}

func newFakeOpenCode() *fakeOpenCode {
	return &fakeOpenCode{down: map[string]bool{}, active: map[string]map[string]bool{},
		perms: map[string][]Permission{}, sessions: map[string]string{}}
}

var errDown = errors.New("connection refused")

func (f *fakeOpenCode) Active(_ context.Context, actor string) (map[string]bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.down[actor] {
		return nil, errDown
	}
	return f.active[actor], nil
}

func (f *fakeOpenCode) Permissions(_ context.Context, actor string) ([]Permission, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.perms[actor], nil
}

func (f *fakeOpenCode) Sessions(context.Context, string, int) ([]OCSession, error) {
	return []OCSession{{ID: "ses_1", Title: "first"}}, nil
}

func (f *fakeOpenCode) Messages(context.Context, string, string, int) ([]Line, error) {
	return []Line{{Role: "user", Text: "look at the logs"}, {Role: "assistant", Text: "done"}}, nil
}

func (f *fakeOpenCode) CreateSession(_ context.Context, actor, _, agent string) (string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.sessions[actor] = agent
	return "ses_1", nil
}

func (f *fakeOpenCode) Prompt(_ context.Context, actor, sessionID, messageID, text string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.down[actor] {
		return errDown
	}
	f.prompts = append(f.prompts, actor+"/"+sessionID+"/"+messageID+"/"+text)
	return nil
}

func (f *fakeOpenCode) ReplyPermission(_ context.Context, actor, sessionID, permissionID, decision string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.replies = append(f.replies, actor+"/"+sessionID+"/"+permissionID+"/"+decision)
	return nil
}

func testConfig() *Config {
	return &Config{
		Host:        "hub.example.test",
		Namespace:   "agents",
		Substrate:   SubstrateConfig{Namespace: "ate-system", Atespace: "sessions", Template: "opencode"},
		OIDC:        OIDCConfig{Issuer: "https://issuer.example.test", ClientID: "hub", OwnerClaim: "sub"},
		Pool:        PoolConfig{Size: 1, QueueLength: 10},
		IdleMinutes: 10,
		Profiles: []Profile{
			{Name: "analysis", Agent: "plan"},
			{Name: "fix", Agent: "build", Connectors: []string{"git"}},
		},
		Connectors: []Connector{{
			Name: "git", Hosts: []string{"git.example.test"},
			Credential: &Credential{Header: "Authorization", Prefix: "Bearer ", URI: "ate-secret://k8s.io/tokens/{user}-git"},
		}},
		Egress: EgressConfig{
			Base:    []Rule{{Protocol: "http", Hosts: []string{"model-gateway.agents.svc.cluster.local"}, Ports: []int32{4000}}},
			Ceiling: Ceiling{Hosts: []string{"*.docs.example.test"}, Ports: []int32{443}},
			Deny:    []string{"secret.docs.example.test"},
		},
	}
}

type harness struct {
	t    *testing.T
	cfg  *Config
	kube client.Client
	ate  *fakeAte
	oc   *fakeOpenCode
	ctrl *controller
	now  time.Time
}

func newHarness(t *testing.T, sessions ...*Session) *harness {
	t.Helper()
	scheme := runtime.NewScheme()
	_ = clientgoscheme.AddToScheme(scheme)
	_ = addToScheme(scheme)
	objs := make([]client.Object, 0, len(sessions))
	for _, s := range sessions {
		s.Namespace = "agents"
		s.Finalizers = append(s.Finalizers, actorFinalizer)
		objs = append(objs, s)
	}
	kube := fake.NewClientBuilder().WithScheme(scheme).WithStatusSubresource(&Session{}).WithObjects(objs...).Build()
	h := &harness{t: t, cfg: testConfig(), kube: kube, ate: newFakeAte(), oc: newFakeOpenCode(), now: time.Date(2026, 1, 1, 9, 0, 0, 0, time.UTC)}
	h.ctrl = &controller{cfg: h.cfg, kube: kube, ate: h.ate, oc: h.oc, now: func() time.Time { return h.now }}
	return h
}

func (h *harness) tick() {
	h.t.Helper()
	if err := h.ctrl.tick(context.Background()); err != nil {
		h.t.Fatal(err)
	}
}

func (h *harness) session(name string) *Session {
	h.t.Helper()
	var s Session
	if err := h.kube.Get(context.Background(), client.ObjectKey{Namespace: "agents", Name: name}, &s); err != nil {
		h.t.Fatal(err)
	}
	return &s
}

func (h *harness) updateStatus(name string, change func(*Session)) {
	h.t.Helper()
	s := h.session(name)
	change(s)
	if err := h.kube.Status().Update(context.Background(), s); err != nil {
		h.t.Fatal(err)
	}
}

func newSession(name, owner, profile string) *Session {
	s := &Session{Spec: SessionSpec{Owner: owner, Profile: profile}}
	s.Name = name
	return s
}
