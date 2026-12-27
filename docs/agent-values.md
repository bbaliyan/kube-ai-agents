# Values of the stack

These are the values of the chart `charts/stack/ai-agents`. The schema is [values.schema.json](../charts/stack/ai-agents/values.schema.json). Start from a file in [examples/](../examples/).

## Rules

- `agents` is a map. The key is the name of the instance. It is also its atespace and, unless you set `namespace`, its namespace.
- Every object is closed. The chart refuses a field that it does not know, and a field of another type.
- Never set a value to `null`. To use a default, omit the field.
- Helm merges maps from file to file, and a later list replaces the earlier list.
- Define each instance in one file. A later file can change one of its fields.

## `sources`

All fields are required.

| Field | Value |
|---|---|
| `sources.agents.repoURL`, `sources.substrate.repoURL` | The https address of this repository and of Agent Substrate. |
| `sources.agents.revision`, `sources.substrate.revision` | A full commit hash of 40 characters, as a quoted string. |
| `sources.substrate.installImageDigest` | The `sha256:` digest of the install image of that commit. |

## `runtime`

| Field | Default | Meaning |
|---|---|---|
| `namespace` | `ate-system` | The namespace of the control plane. Only `ate-system` is accepted. |
| `storage.profile` | `s3-compatible` | `s3-compatible` or `aws`. |
| `storage.endpoint` | none | Required for `s3-compatible`. Refused for `aws`. |
| `storage.bucket` | `substrate-snapshots` | The bucket of the snapshots. Required for `aws`. |
| `storage.region` | `us-east-1` | Required for `aws`. |
| `nodeSelector` | `{}` | The nodes of the workers, the session gate, the mock MCP server and the registration and idle suspend Jobs. |
| `selinuxLevel` | `s0:c100,c200` | The SELinux level. It is the same on every node. |
| `snapshotDetachDelay` | upstream | Use whole minutes or hours with up to five digits, such as `120h`. The minimum is `5m`. |
| `telemetry.enabled` | upstream | OpenTelemetry of the control plane. |
| `trust.originRoots.configMap` | none | `name` and `key` of a ConfigMap in `runtime.namespace`. The egress gateway trusts only the roots in it, so it must hold the public roots too. |
| `workers.replicas`, `workers.cpu`, `workers.memory` | `2`, `"2"`, `4Gi` | Give memory as a positive quantity string such as `8Gi` or `"8589934592"`. A worker must exceed every actor in both CPU and memory. |
| `monitoring.crdStub` | `true` | Make the CRD `PodMonitoring`, for a cluster without the GKE operator. |
| `monitoring.podMonitorLabels` | `{release: prometheus}` | The labels that Prometheus selects PodMonitors by. |

With `s3-compatible`, make the Secret `snapshot-store-keys` in `runtime.namespace`, with the keys `access-key-id` and `secret-access-key`. With `aws`, make no Secret: the workload uses the IAM role of its node. The nodes must allow IMDSv2 with a hop limit of 2. The AWS profile was not run on AWS.

## `images`

Each pin has a default in the chart. Set one to use your own image.

| Field | Value |
|---|---|
| `prAgent`, `opencodeAgent`, `sessionGate` | An image with a `sha256` digest. |
| `taskAgent` | The same, for the type `task` with the stack `python`. |
| `taskAgentDotnet`, `taskAgentNode`, `taskAgentJava` | The same, for the other stacks. |
| `registration` | The `sha256:` digest of the registration image. Idle suspend uses it too. |

## Every instance

| Field | Default | Meaning |
|---|---|---|
| `type` | required | `pr-agent`, `opencode` or `task`. |
| `namespace` | the key | The namespace of the instance. |
| `model` | required | `ollama/` or `openai/` for pr-agent, `openai/` for opencode and task. |
| `cpuMillicores`, `memoryBytes` | `1000`, `2147483648` | The size of each actor. |
| `modelGateway.enabled` | `false` | Required `true` for opencode and task. |
| `modelGateway.routes` | `[]` | Each has `name`, `provider` (`ollama` or `openai`), `url`, and optionally `model` and `apiKeySecret` (`name`, `key`). |
| `modelGateway.mock.enabled` | `true` | Serve the mock models. The default for task is `false`: a task gateway serves one model, the mock or one route. |
| `modelGateway.timeoutSeconds` | `modelTimeoutSeconds` - 10 | The limit of a call to a model server. For opencode and task, the default is 290 and the maximum is 299. |
| `modelGateway.trustedCaPem` | none | A CA of a model server. |
| `idleSuspend.enabled` | `false` | Suspend idle actors. Always `true` for task. |
| `idleSuspend.idleMinutes`, `idleSuspend.schedule` | `10`, `"*/1 * * * *"` | How long to wait and how often to check. |
| `registration.unregister` | `false` | Delete every actor of the instance when you remove it, also those created at run time. With `false`, the actors, their saved sessions and the atespace stay. Always `true` for task, because the pipelines make its actors. |

## pr-agent only

| Field | Default | Meaning |
|---|---|---|
| `gitlabUrl` | required | The address of GitLab. |
| `gitlabExtraUrls` | `[]` | More addresses of the same GitLab. |
| `modelEndpoint` | required without the gateway | The address of the model server. Refused with the gateway. |
| `modelApiKeySecret` | none | `name` and `key` of a Secret. Refused with the gateway. |
| `fallbackModels` | `[]` | The same prefix as `model`. |
| `egressTrustBundle` | `false` | Must be `true` if an address of the actor is https. |
| `idleSuspend.prometheusUrl` | none | Required when idle suspend is on. |
| `idleSuspend.busySignal` | `false` | Never suspend while a command runs. It needs `metricsCollector.enabled` or `metricsEndpoint`. |
| `contextLength`, `modelContextLengths` | `16000`, `{}` | Context lengths in tokens. |
| `runDetails`, `largeReviews`, `maxReviewCalls` | `true`, `true`, `20` | What a review shows and how a large merge request is split. |
| `modelTimeoutSeconds`, `modelStreaming` | `300`, `false` | See the README, "Long answers". |
| `workers`, `maxWorkers`, `retrySameModelOnTimeout`, `modelRetries` | pr-agent decides | See the README, "Fallback models" and "Many reviews at once". |
| `metricsCollector.enabled`, `dashboard.enabled` | `false` | The dashboard needs the collector. |
| `metricsEndpoint`, `metricsApiKeySecret`, `metricsEnvironment` | none, none, `production` | Send metrics to your own endpoint. |
| `globalSettingsRepo`, `useGroupSettingsFile` | none, `false` | See the README, "Shared settings". |
| `webhook` | no shim | The GitLab webhook shim. See below. |

`webhook` takes these fields:

| Field | Default | Meaning |
|---|---|---|
| `allowFrom` | required | One or more NetworkPolicy senders: `namespaceSelector`, `podSelector`, or `ipBlock` with `cidr` and `except`. |
| `port` | `8080` | The port of the shim. |
| `retries`, `perTryTimeoutSeconds`, `timeoutSeconds` | `5`, `60`, `385` | The retry policy between the shim and the agent. GitLab does not wait for it. The total must hold every try and 5 seconds of wait between tries. |
| `accessLog.enabled` | `true` | One log line for each request. |
| `ingressRoute` | off | `enabled`, `host` (required when on), `entryPoints` (`[websecure]`), `tlsSecretName`. |
| `pipeline` | off | `enabled`, `issuer`, `jwksUri`, `namespacePaths` (required when on), `audiences` (`[pr-agent]`), `jwksCa` (`name`, `key`, default `ca.crt`). |

## opencode only

`opencode` takes these fields:

| Field | Default | Meaning |
|---|---|---|
| `baseHost` | required | The host of a user is `<user>.<baseHost>`. |
| `users` | required | Each has `name` (20 characters at most), `email` or `group`, and optionally `connectors` and `env`. |
| `connectors` | `{}` | Each has `urls`, `git`, `credential` or `credentials`, `mcp` and `env`. See the README, "OpenCode agents". |
| `objectStoreUrl` | none | An object store that the actors can reach. |
| `mockMcp.enabled` | `false` | Run the mock MCP server. |
| `access.forwardAuthUrl` | required | The ForwardAuth address of oauth2-proxy. |
| `access.middlewares`, `access.signInMiddlewares` | `[]` | More Traefik Middlewares. |
| `access.entryPoints`, `access.tlsSecretName` | `[websecure]`, none | The Traefik route of each user. |
| `access.ingressFrom` | Traefik in the namespace `traefik` | The senders that reach the session gate. |

A credential has `secretName` and `key`, and optionally `header` (`Authorization`) and `prefix` (`Bearer `, or `Basic ` on `Authorization` for a git connector). `{user}` in `secretName` is the user name. URLs of a connector are https only.

## task only

`task` takes these fields:

| Field | Default | Meaning |
|---|---|---|
| `stack` | `python` | The language of the repo: `python`, `dotnet`, `node` or `java`. It selects the image. |
| `git.url`, `git.project` | required | The address of GitLab and the path of the one repo, such as `group/shop`. Use https. `http` is possible only for a name that ends with `.svc` or `.svc.cluster.local`. The same rule holds for `packages.url`. |
| `git.secret` | required | `name` and `key` of a Secret with the base64 form of `<user>:<password>`. Use a deploy token with only `read_repository`. |
| `packages.url`, `packages.paths`, `packages.secret` | none | The package server, the paths that an actor can read and the Secret, in the same form. Each path starts and ends with `/`. Set all three or none. For a stack other than `python`, set one path: the directory of its package archives. |
| `trustedCaPem` | none | A CA of GitLab and of the package server. |
| `baseHost` | required | The host of a task is `<task id>.<baseHost>`. |
| `access` | | The fields of `opencode.access`. |
| `access.userHeader` | `X-Auth-Request-User` | The header of the login with the user. The gate compares it with `webUser` of the record. It must start with `X-` or `Remote-`. |
| `contextLength`, `outputLength` | required | The limits of the model in tokens. |
| `maxActiveMinutes` | `120` | Suspend an actor that is awake for this long, busy or not. |
| `accounts.start`, `accounts.publish`, `accounts.cleanUp` | required | `namespace` and `name` of three different ServiceAccounts of your runners. They cannot be in the namespace of an agent, of Argo CD or of the control plane. No other task agent can use them. |
| `accounts.review` | none | The ServiceAccount of a trusted runner in its own namespace. Required with `review`. |
| `review` | none | The project ID, policy revision and allowed model routes for [read-only reviews](review.md). |
| `handoff` | none | Opt-in config for handoff approval verification in `task-tools start`. Set `projectId` (the GitLab numeric ID of the task project), `auditAuthorId` (the GitLab user ID of the audit bot), `policyProject` (the path of the policy repo, such as `group/policy`), `policyRevision` (the full commit of the approved policy), `location` (`local` or `cloud`), and optionally `policyFile` (default `handoff-policy.json`). The chart adds these plus the route alias and the upstream model URL to the `handoff` key of the task ConfigMap. When `location` is `cloud`, `modelGateway.routes[0].url` must be https. `task-start` needs a read-only policy token at `/var/run/task/policy/token`; see the [pipelines README](../pipelines/README.md). All IDs are set at deployment. |
| `publishFrom` | `[]` | The NetworkPolicy senders that can read a bundle. With no entry, nobody can. |
| `modelTo` | `[]` | The NetworkPolicy receivers of the model server. Required with a route. |

## Generated values

You cannot set these.

| Value | What the chart makes |
|---|---|
| Atespace | The key of the instance. |
| Actor | `pr-agent` for pr-agent. The user name for opencode. For task, the pipeline makes `<task id>-<base commit>`. |
| Applications | `<key>` and `<key>-<part>`. |
| Projects | `ai-agents-stack` and `ai-agent-<key>`. |
| Accounts | `<key>-deployer`, `<key>-registration`, `<key>-webhook`, `<key>-session-gate`, `<key>-task-gate`, `<key>-idle-suspend`. |
| Trust lists | The owner of each atespace, the router allow-list and the credential policy. |
| Internal values | The token between the shim and the actor, and the password between the gate and the actor. |

## What the chart refuses

The render fails and names the field. Some rules are in the parent chart and some in the child charts. A render of the parent alone does not find a failure of a child, and Argo CD can then apply the other objects. Before you apply your values, run this command from the root of this repository:

```sh
python3 tests/test_examples.py <your file> [<your overlay> ...]
```

The command is offline and has limits. See [Check your values](../README.md#check-your-values).

- A key that is not 1 to 20 lowercase letters, digits or `-`, starting with a letter.
- The key `argocd`, `default`, `substrate`, `ate-system`, `ai-agents`, `ai-agents-stack`, or one that starts with `kube-`.
- A namespace that two instances share, or `argocd`, `default`, `ate-system` or `kube-*`.
- Two instances that would make the same Application name or the same host.
- An actor that is not smaller than a worker.
- A task gateway that serves more than one model, or one with a route and no `task.modelTo`.
- One account for two of `task.accounts`, or for two task agents. With one account for two agents, a job of one could start, read or delete the tasks of the other.
- An account of `task.accounts` in the namespace of an agent, of Argo CD or of the control plane.
- A `helmValues` field, or any other field that the schema does not list.
