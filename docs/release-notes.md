# Release notes: the keyed agent map

This release breaks the values of the chart `ai-agents`. There is no upgrade path: install it on a new cluster, and keep an existing cluster on its pin.

## Changes

- `agents` is a map, not a list. The key replaces `name`, `atespace` and `actorName`.
- `sources`, `runtime` and `images` replace `self`, `substrate` and the image fields of an agent.
- `runtime.trust.originRoots.configMap` replaces the inline CA PEM of the install.
- Both actor and registration inputs now use `s3://<bucket>/actors` in place of `objectstore://<bucket>`. Existing snapshots are not migrated.
- `runtime.storage.profile: aws` uses the IAM role of the node. It needs no Secret.
- `idleSuspend.busySignal` replaces `idleSuspend.helmValues.busy.enabled`.
- Every `helmValues` field, `actorHelmValues` and `opencode.serverPassword` are gone.
- The chart refuses an unknown field and a `null`.

## One owner of the control plane

The service account `substrate-operator` is the only owner of the control plane. The registration account of an agent owns its atespace only, and `ate-client` has no rights. No account of an agent has a right in the Kubernetes namespace of the control plane. Set three revisions in one commit, and label the namespace of each instance with `ate.dev/api-access: "true"`. See [Move an existing stack to one owner](../README.md#move-an-existing-stack-to-one-owner).

## Chart paths

Change `path` in your Application when you move your pin.

| Old path | New path |
|---|---|
| `charts/ai-agent` | `charts/stack/ai-agents` |
| `charts/substrate-stack` | `charts/runtime/substrate-stack` |
| `charts/substrate-credential-policy` | `charts/runtime/credential-policy` |
| `charts/agent` | `charts/instance/agent` |
| `charts/substrate-idle-suspend` | `charts/services/idle-suspend` |
| `charts/model-gateway` | `charts/services/model-gateway` |
| `charts/session-gate` | `charts/services/session-gate` |
| `charts/mock-mcp` | `charts/services/mock-mcp` |
| `charts/pr-agent-webhook` | `charts/types/pr-agent/webhook` |
| `charts/pr-agent-metrics` | `charts/types/pr-agent/metrics` |

## Clean install

Follow [Install](../README.md#install).
