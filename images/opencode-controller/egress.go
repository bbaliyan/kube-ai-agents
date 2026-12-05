package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"slices"
	"strings"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
	"google.golang.org/protobuf/proto"
)

// maxRules is the limit of rules in one egress policy of Agent Substrate.
const maxRules = 256

var defaultGrantPorts = []int32{443}

// desiredEgress joins three layers: the base rules of the admin, the connectors of the session and its
// grants. The admin ceiling bounds the grants, the deny list holds for every layer, and a credential
// names only the owner of the session.
func desiredEgress(cfg *Config, s *Session) ([]*ateapi.EgressRule, error) {
	var rules []*ateapi.EgressRule
	for _, r := range cfg.Egress.Base {
		hosts := allowed(r.Hosts, cfg.Egress.Deny)
		if len(hosts) == 0 {
			continue
		}
		rule, err := baseRule(r.Protocol, hosts, r.Ports)
		if err != nil {
			return nil, err
		}
		rules = append(rules, rule)
	}

	for _, name := range s.Spec.Connectors {
		c := cfg.connector(name)
		if c == nil {
			continue
		}
		hosts := allowed(c.Hosts, cfg.Egress.Deny)
		if len(hosts) == 0 {
			continue
		}
		https := &ateapi.HttpsRule{Hostnames: hosts, Ports: ports(c.Ports)}
		if c.Credential != nil {
			https.Effects = &ateapi.HttpRuleEffects{ReplaceHeaders: []*ateapi.CredentialHeader{{
				Header:        c.Credential.Header,
				Prefix:        c.Credential.Prefix,
				CredentialUri: strings.ReplaceAll(c.Credential.URI, "{user}", userKey(s.Spec.Owner)),
			}}}
		}
		rules = append(rules, &ateapi.EgressRule{Https: https})
	}

	byPort := map[int32][]string{}
	var grantPorts []int32
	for _, g := range s.Spec.Grants {
		if !grantable(cfg, g) {
			continue
		}
		if _, seen := byPort[g.Port]; !seen {
			grantPorts = append(grantPorts, g.Port)
		}
		if !slices.Contains(byPort[g.Port], g.Host) {
			byPort[g.Port] = append(byPort[g.Port], g.Host)
		}
	}
	for _, port := range grantPorts {
		rules = append(rules, &ateapi.EgressRule{Https: &ateapi.HttpsRule{
			Hostnames: byPort[port], Ports: ports([]int32{port}),
		}})
	}

	if len(rules) > maxRules {
		return nil, fmt.Errorf("the egress policy has %d rules, and the limit is %d", len(rules), maxRules)
	}
	for _, r := range rules {
		if n := len(hostnames(r)); n > maxRules {
			return nil, fmt.Errorf("an egress rule has %d host names, and the limit is %d", n, maxRules)
		}
	}
	return rules, nil
}

// grantable reports whether the ceiling of the admin allows the grant: an exact host name that a
// ceiling pattern matches, on a ceiling port, and not on the deny list.
func grantable(cfg *Config, g Grant) bool {
	if g.Host == "" || strings.Contains(g.Host, "*") || g.Host != strings.ToLower(g.Host) {
		return false
	}
	ceilingPorts := cfg.Egress.Ceiling.Ports
	if len(ceilingPorts) == 0 {
		ceilingPorts = defaultGrantPorts
	}
	if !slices.Contains(ceilingPorts, g.Port) {
		return false
	}
	inCeiling := slices.ContainsFunc(cfg.Egress.Ceiling.Hosts, func(p string) bool { return matches(p, g.Host) })
	return inCeiling && len(allowed([]string{g.Host}, cfg.Egress.Deny)) == 1
}

// allowed drops every host pattern that could reach a denied host.
func allowed(hosts, deny []string) []string {
	var out []string
	for _, h := range hosts {
		if !slices.ContainsFunc(deny, func(d string) bool { return overlap(h, d) }) {
			out = append(out, h)
		}
	}
	return out
}

// matches applies the pattern syntax of Agent Substrate: "*" matches every name, and "*.<suffix>"
// matches exactly one more label in front of the suffix.
func matches(pattern, host string) bool {
	switch {
	case pattern == "*":
		return true
	case strings.HasPrefix(pattern, "*."):
		label, rest, found := strings.Cut(host, ".")
		return found && label != "" && label != "*" && rest == pattern[2:]
	default:
		return pattern == host
	}
}

// overlap reports whether two patterns match at least one common name.
func overlap(a, b string) bool {
	if a == b || a == "*" || b == "*" {
		return true
	}
	wildA, wildB := strings.HasPrefix(a, "*."), strings.HasPrefix(b, "*.")
	switch {
	case wildA && wildB:
		return a == b
	case wildA:
		return matches(a, b)
	case wildB:
		return matches(b, a)
	}
	return false
}

func baseRule(protocol string, hosts []string, p []int32) (*ateapi.EgressRule, error) {
	switch protocol {
	case "http":
		return &ateapi.EgressRule{Http: &ateapi.HttpRule{Hostnames: hosts, Ports: ports(p)}}, nil
	case "https":
		return &ateapi.EgressRule{Https: &ateapi.HttpsRule{Hostnames: hosts, Ports: ports(p)}}, nil
	case "tls_passthrough":
		if len(p) == 0 {
			return nil, fmt.Errorf("a tls_passthrough rule needs ports")
		}
		return &ateapi.EgressRule{TlsPassthrough: &ateapi.TlsPassthroughRule{Hostnames: hosts, Ports: ports(p)}}, nil
	}
	return nil, fmt.Errorf("unknown egress protocol %q", protocol)
}

// ports leaves the ports unset when there are none, so the default port of the protocol applies.
func ports(p []int32) *ateapi.Ports {
	if len(p) == 0 {
		return nil
	}
	return &ateapi.Ports{Numbers: p}
}

func hostnames(r *ateapi.EgressRule) []string {
	switch {
	case r.GetHttp() != nil:
		return r.GetHttp().GetHostnames()
	case r.GetHttps() != nil:
		return r.GetHttps().GetHostnames()
	}
	return r.GetTlsPassthrough().GetHostnames()
}

func egressHash(rules []*ateapi.EgressRule) string {
	b, err := proto.MarshalOptions{Deterministic: true}.Marshal(&ateapi.EgressPolicy{Rules: rules})
	if err != nil {
		panic(err) // a policy built from Go values always marshals
	}
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:8])
}
