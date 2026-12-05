package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
)

// Config is the file that the chart renders from its values.
type Config struct {
	// Host is the public host of the controller. Each session is served at <session>.<Host>.
	Host        string          `json:"host"`
	Namespace   string          `json:"namespace"`
	Substrate   SubstrateConfig `json:"substrate"`
	OIDC        OIDCConfig      `json:"oidc"`
	Pool        PoolConfig      `json:"pool"`
	IdleMinutes int             `json:"idleMinutes"`
	Profiles    []Profile       `json:"profiles"`
	Connectors  []Connector     `json:"connectors"`
	Egress      EgressConfig    `json:"egress"`
}

type SubstrateConfig struct {
	Namespace      string            `json:"namespace"`
	Atespace       string            `json:"atespace"`
	Template       string            `json:"template"`
	WorkerSelector map[string]string `json:"workerSelector"`
}

type OIDCConfig struct {
	Issuer     string   `json:"issuer"`
	ClientID   string   `json:"clientID"`
	Scopes     []string `json:"scopes"`
	OwnerClaim string   `json:"ownerClaim"`
}

type PoolConfig struct {
	// Size is the number of actors that may hold a worker at once.
	Size int `json:"size"`
	// QueueLength is the number of sessions that may wait for a worker.
	QueueLength int `json:"queueLength"`
}

// Profile is a use case: the OpenCode agent of the first session and the connectors that start on.
type Profile struct {
	Name        string   `json:"name"`
	Description string   `json:"description"`
	Agent       string   `json:"agent"`
	Connectors  []string `json:"connectors"`
}

// Connector is a named set of endpoints with an optional credential, reviewed by the admin.
type Connector struct {
	Name       string      `json:"name"`
	Hosts      []string    `json:"hosts"`
	Ports      []int32     `json:"ports"`
	Credential *Credential `json:"credential,omitempty"`
}

// Credential is injected by the egress gateway. The token {user} in URI becomes the user key of the
// session owner, so a session gets only the credential of its owner.
type Credential struct {
	Header string `json:"header"`
	Prefix string `json:"prefix"`
	URI    string `json:"uri"`
}

type EgressConfig struct {
	// Base rules reach every session: the model gateway and the object store.
	Base []Rule `json:"base"`
	// Ceiling holds the host patterns and ports that a user may grant.
	Ceiling Ceiling `json:"ceiling"`
	// Deny holds host patterns that no connector and no grant reaches.
	Deny []string `json:"deny"`
}

type Ceiling struct {
	Hosts []string `json:"hosts"`
	Ports []int32  `json:"ports"`
}

// Rule is one egress rule of the admin. Protocol is http, https or tls_passthrough.
type Rule struct {
	Protocol string   `json:"protocol"`
	Hosts    []string `json:"hosts"`
	Ports    []int32  `json:"ports"`
}

func loadConfig(path string) (*Config, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var c Config
	if err := json.Unmarshal(b, &c); err != nil {
		return nil, fmt.Errorf("parse %s: %w", path, err)
	}
	return &c, c.validate()
}

func (c *Config) validate() error {
	var errs []error
	need := func(v, name string) {
		if v == "" {
			errs = append(errs, fmt.Errorf("%s must be set", name))
		}
	}
	need(c.Host, "host")
	need(c.Namespace, "namespace")
	need(c.Substrate.Namespace, "substrate.namespace")
	need(c.Substrate.Atespace, "substrate.atespace")
	need(c.Substrate.Template, "substrate.template")
	need(c.OIDC.Issuer, "oidc.issuer")
	need(c.OIDC.ClientID, "oidc.clientID")
	need(c.OIDC.OwnerClaim, "oidc.ownerClaim")
	if c.Pool.Size < 1 {
		errs = append(errs, errors.New("pool.size must be at least 1"))
	}
	if c.IdleMinutes < 1 {
		errs = append(errs, errors.New("idleMinutes must be at least 1"))
	}
	if len(c.Profiles) == 0 {
		errs = append(errs, errors.New("profiles must not be empty"))
	}
	for _, p := range c.Profiles {
		for _, name := range p.Connectors {
			if c.connector(name) == nil {
				errs = append(errs, fmt.Errorf("profile %s names the unknown connector %s", p.Name, name))
			}
		}
	}
	return errors.Join(errs...)
}

func (c *Config) profile(name string) *Profile {
	i := slices.IndexFunc(c.Profiles, func(p Profile) bool { return p.Name == name })
	if i < 0 {
		return nil
	}
	return &c.Profiles[i]
}

func (c *Config) connector(name string) *Connector {
	i := slices.IndexFunc(c.Connectors, func(k Connector) bool { return k.Name == name })
	if i < 0 {
		return nil
	}
	return &c.Connectors[i]
}
