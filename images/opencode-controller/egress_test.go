package main

import (
	"fmt"
	"slices"
	"strings"
	"testing"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
)

func allHosts(rules []*ateapi.EgressRule) []string {
	var out []string
	for _, r := range rules {
		out = append(out, hostnames(r)...)
	}
	return out
}

func credentialURIs(rules []*ateapi.EgressRule) []string {
	var out []string
	for _, r := range rules {
		for _, h := range r.GetHttps().GetEffects().GetReplaceHeaders() {
			out = append(out, h.GetCredentialUri())
		}
	}
	return out
}

func mustEgress(t *testing.T, cfg *Config, s *Session) []*ateapi.EgressRule {
	t.Helper()
	rules, err := desiredEgress(cfg, s)
	if err != nil {
		t.Fatal(err)
	}
	return rules
}

func TestANewSessionReachesOnlyTheBaseRules(t *testing.T) {
	rules := mustEgress(t, testConfig(), newSession("s-a", "alice", "analysis"))
	if got := allHosts(rules); !slices.Equal(got, []string{"model-gateway.agents.svc.cluster.local"}) {
		t.Fatalf("hosts = %v", got)
	}
	if rules[0].GetHttp().GetPorts().GetNumbers()[0] != 4000 {
		t.Fatalf("rule = %v", rules[0])
	}
}

func TestTheCeilingWins(t *testing.T) {
	s := newSession("s-a", "alice", "analysis")
	s.Spec.Grants = []Grant{
		{Host: "api.docs.example.test", Port: 443}, // allowed
		{Host: "evil.example.test", Port: 443},     // outside the host patterns
		{Host: "api.docs.example.test", Port: 22},  // outside the ports
		{Host: "*.docs.example.test", Port: 443},   // a grant names one host
		{Host: "a.b.docs.example.test", Port: 443}, // the pattern matches one label only
		{Host: "API.docs.example.test", Port: 443}, // not normalized
	}
	got := allHosts(mustEgress(t, testConfig(), s))
	want := []string{"model-gateway.agents.svc.cluster.local", "api.docs.example.test"}
	if !slices.Equal(got, want) {
		t.Fatalf("hosts = %v, want %v", got, want)
	}
}

func TestTheDenyListHolds(t *testing.T) {
	cfg := testConfig()
	cfg.Egress.Deny = []string{"secret.docs.example.test", "*.internal.example.test", "model-gateway.agents.svc.cluster.local"}
	cfg.Connectors = append(cfg.Connectors,
		Connector{Name: "wide", Hosts: []string{"*.docs.example.test", "ok.example.test"}},
		Connector{Name: "inner", Hosts: []string{"db.internal.example.test"}},
	)
	s := newSession("s-a", "alice", "analysis")
	s.Spec.Connectors = []string{"wide", "inner"}
	s.Spec.Grants = []Grant{{Host: "secret.docs.example.test", Port: 443}}
	got := allHosts(mustEgress(t, cfg, s))
	if !slices.Equal(got, []string{"ok.example.test"}) {
		t.Fatalf("hosts = %v, want only ok.example.test", got)
	}
}

func TestACredentialGoesOnlyToItsOwner(t *testing.T) {
	cfg := testConfig()
	alice, bob := newSession("s-a", "alice", "fix"), newSession("s-b", "bob", "fix")
	alice.Spec.Connectors, bob.Spec.Connectors = []string{"git"}, []string{"git"}
	alice.Spec.Grants = []Grant{{Host: "api.docs.example.test", Port: 443}}

	a, b := credentialURIs(mustEgress(t, cfg, alice)), credentialURIs(mustEgress(t, cfg, bob))
	if len(a) != 1 || !strings.Contains(a[0], userKey("alice")) || len(b) != 1 || !strings.Contains(b[0], userKey("bob")) {
		t.Fatalf("credentials: alice %v, bob %v", a, b)
	}
	if slices.Contains(allHosts(mustEgress(t, cfg, bob)), "api.docs.example.test") {
		t.Fatal("a grant of alice reached a session of bob")
	}
	for _, r := range mustEgress(t, cfg, alice) {
		if slices.Contains(hostnames(r), "api.docs.example.test") && r.GetHttps().GetEffects() != nil {
			t.Fatal("a grant carries a credential")
		}
	}
}

func TestUserKeysDoNotCollide(t *testing.T) {
	if userKey("a.b") == userKey("a-b") || userKey("Alice") == userKey("alice") {
		t.Fatal("two owners share a user key")
	}
	if k := userKey("jane.doe@example.test"); !strings.HasPrefix(k, "jane-doe-example-test-") {
		t.Fatalf("key = %s", k)
	}
}

func TestAtMost256Rules(t *testing.T) {
	cfg := testConfig()
	s := newSession("s-a", "alice", "analysis")
	for i := range 256 {
		name := fmt.Sprintf("c%d", i)
		cfg.Connectors = append(cfg.Connectors, Connector{Name: name, Hosts: []string{name + ".example.test"}})
		s.Spec.Connectors = append(s.Spec.Connectors, name)
	}
	if _, err := desiredEgress(cfg, s); err == nil || !strings.Contains(err.Error(), "257 rules") {
		t.Fatalf("err = %v, want the limit of 256 rules", err)
	}
	s.Spec.Connectors = s.Spec.Connectors[1:]
	if _, err := desiredEgress(cfg, s); err != nil {
		t.Fatalf("256 rules: %v", err)
	}
}

func TestGrantsShareARuleForEachPort(t *testing.T) {
	cfg := testConfig()
	cfg.Egress.Ceiling.Ports = []int32{443, 8443}
	s := newSession("s-a", "alice", "analysis")
	s.Spec.Grants = []Grant{{Host: "a.docs.example.test", Port: 443}, {Host: "b.docs.example.test", Port: 443}, {Host: "a.docs.example.test", Port: 8443}}
	if rules := mustEgress(t, cfg, s); len(rules) != 3 {
		t.Fatalf("rules = %v, want the base rule and one rule for each port", rules)
	}
}

func TestPatternOverlap(t *testing.T) {
	for _, c := range []struct {
		a, b string
		want bool
	}{
		{"*.a.test", "x.a.test", true},
		{"*.a.test", "a.test", false},
		{"*.a.test", "x.y.a.test", false},
		{"*.a.test", "*.b.a.test", false},
		{"*", "x.test", true},
		{"x.test", "x.test", true},
		{"x.test", "y.test", false},
	} {
		if got := overlap(c.a, c.b); got != c.want {
			t.Errorf("overlap(%q, %q) = %v", c.a, c.b, got)
		}
	}
}
