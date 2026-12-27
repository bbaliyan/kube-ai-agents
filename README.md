# kube-ai-agents

Helm charts that run AI agents on Agent Substrate with Argo CD.

You point one Argo CD Application at the chart `charts/stack/ai-agents` and list your agents in its values. The chart makes the rest. [docs/agent-values.md](docs/agent-values.md) lists every value, and [docs/release-notes.md](docs/release-notes.md) lists what changed. This repository holds no environment values: the GitLab address, the model, the storage and the names of your Secrets are yours to set.

Each agent can run a model gateway with a mock model. The mock answers at once and calls no model, so you can test the whole path of an agent on a cluster without a model server. See [Test an agent without a model](#test-an-agent-without-a-model).

## Charts

The directories of `charts/` name the job of each chart. A chart is in one directory only, and a directory holds the charts that do one job.

| Directory | Job |
|---|---|
| `charts/stack/` | The chart that you point an Application at. |
| `charts/runtime/` | The control plane that all agents share. |
| `charts/instance/` | One agent: its Applications and its deployment account. |
| `charts/services/` | Services that any agent type can use. |
| `charts/types/<type>/` | Charts that only one agent type uses. |

| Chart | What it renders | Who calls it |
|---|---|---|
| `charts/stack/ai-agents` | The parent. The Argo CD project `ai-agents-stack`, one project for each agent, the Application `substrate` and one Application for each agent. | You. One Application of yours points at it. |
| `charts/runtime/substrate-stack` | The shared control plane as four Applications: the credential policy, the install, the atespaces and the workers. | The Application `substrate` of the parent. |
| `charts/runtime/credential-policy` | The namespace policy of the credential provider, built from the list of agents. | The Application `substrate-credential-policy` of the stack. |
| `charts/runtime/agent-task` | The custom resource `AgentTask`, the record of one task. See [Task record](#task-record). | The Application `substrate-agent-task` of the stack, once, when an agent of type `task` exists. |
| `charts/instance/agent` | One agent of type `pr-agent`, `opencode` or `task`. The Applications of its actors, its registration, idle suspend and model gateway, and the Applications of its type. Also its deployment account: the Roles, the bindings and the admission policies. | The Application of the agent, from the parent. |
| `charts/services/idle-suspend` | A CronJob that suspends idle actors, from Prometheus metrics or from a busy probe that asks the actor. | The Application `<name>-idle-suspend` of the agent. |
| `charts/services/model-gateway` | A LiteLLM proxy that serves one agent its models, a mock model and scripted mock models for tests. | The Application `<name>-model-gateway` of the agent. |
| `charts/services/session-gate` | A proxy in front of atenet-router that keeps an open OpenCode tab from waking a suspended actor, and the routes of the users. | The Application `<name>-session-gate` of an OpenCode agent. |
| `charts/services/task-gate` | The session gate in task mode: one web address for each task, the port of the publisher and the port of the busy probe. See [Task gate](#task-gate). | The Application `<name>-task-gate` of a task agent. |
| `charts/services/access-proxy` | An Envoy between the actors of one instance and its repo, packages and model. See [Access proxy](#access-proxy). | The Application `<name>-access-proxy` of a task agent. |
| `charts/services/mock-mcp` | A mock MCP server for tests: the reference server `server-everything`. | The Application `<name>-mock-mcp` of an OpenCode agent. |
| `charts/types/pr-agent/webhook` | The GitLab webhook shim, an Envoy proxy. | The Application `<name>-webhook` of an agent with `webhook` set. |
| `charts/types/pr-agent/metrics` | An OpenTelemetry collector for the metrics of pr-agent, and its dashboard. | The Application `<name>-metrics` of an agent with `metricsCollector.enabled`. |

The directory of a chart is not its name. The `name` in `Chart.yaml`, the release names and the Application names did not change when the charts moved, because the names of objects depend on them. The idle suspend chart, for example, names its Role from its chart name, and the deployment account of an agent is allowed to write that Role. Do not rename a chart for the sake of its directory.

### Inside the chart `agent`

| Path under `templates/` | What it holds |
|---|---|
| `_helpers.tpl` | What every type shares: address checks, the model gateway inputs, the dispatch to the actor builder of the type and the metadata of every Application. |
| `applications/` | The Applications that every type has: `actor`, `registration`, `idle-suspend` and `model-gateway`. |
| `types/pr-agent/` | The actor builder `_actors.tpl`, the route input `_routes.tpl` and the Applications `webhook` and `metrics`. |
| `types/opencode/` | The actor builder `_actors.tpl`, the route input `_routes.tpl` and the Applications `session-gate` and `mock-mcp`. |
| `types/task/` | The actor builder `_actors.tpl`, the route input `_routes.tpl` and the Applications `access-proxy` and `task-gate`. |
| `access/` | The deployment account of the agent. `deployer-rbac.yaml` holds the account, its Roles and its bindings. `deployer-policies.yaml` holds the admission policies that limit it. `task-accounts.yaml` holds the rights of the runner accounts of a task agent. No Application is made here. |

The code of the inline patch of pr-agent is `files/pr-agent/actor_patch.py`.

### Add an agent type

1. Add the type to the closed shapes in `charts/stack/ai-agents/values.schema.json`: its `$defs` entry and the branch of `$defs.agent`.
2. Add its defaults to `ai-agent.stack` in `charts/stack/ai-agents/templates/_helpers.tpl`. Check its Application names and hosts there for duplicates.
3. Make `charts/instance/agent/templates/types/<type>/_actors.tpl`. It must define `agent.<type>Actors`, which returns the list of actors as JSON.
4. Add one branch for the type to `agent.actors` in `charts/instance/agent/templates/_helpers.tpl`.
5. If the type has Applications of its own, make them as `types/<type>/<name>.yaml` and start each with `include "agent.application"`. If the Application needs a chart, make it in `charts/types/<type>/<name>/` and put its test values in `tests/values/<name>/`.
6. If the type makes routes, make `types/<type>/_routes.tpl` and read it in `access/deployer-policies.yaml`. If an Application of the type makes another kind of object, add its rule to the Role in `access/deployer-rbac.yaml`. A render test fails when the account cannot write what a child makes.
7. Check the places that switch on the type, and add the type where it differs: `agent.gatewayServed` in `_helpers.tpl`, the access bindings in `applications/registration.yaml`, the probe in `applications/idle-suspend.yaml`, the flags in `charts/stack/ai-agents/templates/substrate.yaml` and the `agentType` values of `charts/services/model-gateway` (the enum in its schema and the files in `files/mock/` and `files/scripts/`).
8. Add the fields of the type to [docs/agent-values.md](docs/agent-values.md) and an example to `examples/`.
9. Add `tests/values/ai-agents/<type>.yaml`, and add the type to `tests/values/ai-agents/mixed.yaml`.
10. Extend the four explicit cases in `tests/render.sh`. Adding a fixture alone does not run these checks.
    - Add the deployment to the `deployed` loop for RBAC and admission checks.
    - Add the fixture to the `stack` loop to render its child Applications.
    - Compare the agent alone and in the mixed stack. Check isolation against each other agent.
    - Add the agent to `namespaces` and check its identity, project and sync waves.
11. Run `make test-commit`. Verify that the new cases run and that every chart is reached.

The Applications `substrate` and one for each agent use the shared project `ai-agents-stack`. It allows this repository, the Agent Substrate repository, and the namespaces `argocd`, of the control plane and of each agent. Each agent also has its own project, named `ai-agent-<name>`. The project allows the same repositories, the namespace of the agent and of the control plane, and no cluster-scoped kind. Every child Application of the agent uses that project. The parent passes its name to the `agent` chart in the value `project`.

## How it fits together

1. The project `ai-agents-stack` and the project of each agent sync first (wave -1).
2. The Application `substrate` syncs next (wave 0). Inside it, the credential policy comes first, then the install, then the atespaces and the workers.
3. One Application for each agent syncs last (wave 1). Inside it, the actor, the shim, the collector and the model gateway come first, then the registration, then idle suspend.

Argo CD does not assess the health of a child Application unless the platform has a health rule for the Application kind. Without that rule, a wave only sets the order of creation and does not wait for the previous wave to be ready. The charts work either way, but a strict order needs the rule.

The control plane has one owner: the service account `substrate-operator` in `ate-system`. The Application `substrate-atespaces` runs its Job. The Job makes one atespace for each agent, and gives the registration account of that agent the role `owner` in it. It is the only owner: the Job removes every other one. The Job deletes the empty atespace of a removed agent. It fails, and names the account, if an account outside the namespace of an agent can reach its atespace. An agent account has no right in the atespace of another agent, and it cannot create an atespace. The registration of a new agent waits for its role, so the order of the syncs does not matter.

The router allow-list holds the shim of each agent that has a webhook, and the session gate or the task gate of each agent that has one. The chart builds both lists from `agents`, so you do not write them.

> **Warning:** the instances of one stack are not isolated from each other at the router. If two instances must not trust each other, put them in separate clusters.

The router of Agent Substrate v1.1.0 only verifies that a caller is on the allow-list. A caller on the list can reach every actor of every atespace, and wake it. Upstream has no list for each atespace. The password of OpenCode does not help: it is a constant, not a secret.

- The Pods with the account of a shim or a gate can reach the actors of the other instances.
- The deployment account of such an instance can too, because it can start a Pod with that account.
- An actor cannot. It has no certificate of an account on the list.

## Install

This is a clean install. Start on a cluster that has no earlier release of these charts. The cluster needs Argo CD 3.3 or later, Traefik, External Secrets and, for metrics and idle suspend, Prometheus. Older versions of Argo CD do not know the hook that removes an instance. Nothing then removes its finalizers, so an Application with `registration.unregister: true` never goes.

Argo CD orders the waves only if it assesses the health of a child Application. Verify that your platform has a health rule for the Application kind.

1. Copy the example in [examples/](examples/) that is closest to your stack.
2. Set `sources` to the commits and the install image digest of your release.
3. Set `runtime.storage`. See [Snapshot store](#snapshot-store).
4. Add one entry to `agents` for each instance.
5. Run `python3 tests/test_examples.py <your file>`. Give an overlay file after it. See [Check your values](#check-your-values).
6. Make the namespace of each instance, with the labels `pod-security.kubernetes.io/enforce: restricted` and `ate.dev/api-access: "true"`. See [The way to the control plane](#the-way-to-the-control-plane).
7. Make the Secrets of each instance in its namespace.
8. Make the namespace `ate-system`.
9. If you use an S3-compatible store, make the Secret `snapshot-store-keys` in it.
10. If you set `runtime.trust.originRoots.configMap`, make that ConfigMap in it.
11. Point one Argo CD Application at `charts/stack/ai-agents` with your values.

| Secret | When |
|---|---|
| `gitlab-pr-agent`, keys `token` and `WEBHOOK_SECRET` | Each pr-agent instance. |
| The Secret that `modelApiKeySecret` or a route names | The model server needs a key. |
| The Secrets that the connectors name | Each opencode instance with connectors. |

### The way to the control plane

The registration Job, the idle suspend CronJob and the session gate call the Service `api` in `ate-system`. A NetworkPolicy of Agent Substrate admits only Pods in a namespace with the label `ate.dev/api-access=true`. The server then checks the token and the role of the account.

- You own the namespace, so you set the label. The charts make no namespace and change none.
- If the label is missing, the registration Job stops after 15 minutes and its log names the label. Idle suspend fails and suspends nothing. The actors keep working.
- The operator needs no label on `ate-system`: its chart makes a NetworkPolicy for its Job.
- Give this label to no namespace that runs code of others, such as a namespace of CI runners.

Never give an account of an agent `pods/portforward`, or `list` on Pods, in `ate-system`. A forward to a Pod of `atenet-egress` reaches listeners that trust each caller. They give out the credentials of every actor.

### Check your values

A render of the parent chart alone is not enough. Some rules are in the child charts. For example, the chart of an agent refuses an https address with `egressTrustBundle: false`.

1. Check out this repository at `sources.agents.revision`.
2. Run `python3 tests/test_examples.py <your file> [<your overlay> ...]`. It needs Helm and Python with PyYAML.
3. If it fails, fix the value that the error names.

The command renders the parent chart and every chart of this repository below it, with the values that Argo CD would pass. It does not use a cluster. It does not render the charts of Agent Substrate. It does not check Secrets, images, custom resource definitions, admission policies or the network.

### Examples

| Example | What it shows |
|---|---|
| `minimal.yaml` | One reviewer. |
| `reviewer.yaml` | https with actor trust, the gateway, the webhook, the dashboard and idle suspend. |
| `opencode.yaml` | OpenCode with users, a connector and idle suspend. |
| `task.yaml` | One instance for the tasks of one repo. |
| `mixed.yaml` | A pr-agent and an OpenCode agent in one stack. |
| `overlays/second-reviewer.yaml` | One more reviewer on top of `mixed.yaml`. |
| `empty.yaml` | The control plane with no instance. |
| `aws.yaml` | The snapshot store on AWS. |
| `in-cluster-gitlab.yaml`, `external-gitlab.yaml` | Complete stacks for an in-cluster and an external GitLab. |

## Snapshot store

Create one bucket for the stack. The actor and registration charts both use `s3://<bucket>/actors`. The snapshot location contributes to the template name.

For an S3-compatible store:

1. Set `runtime.storage.endpoint`, and `bucket` if it is not `substrate-snapshots`.
2. Make the Secret `snapshot-store-keys` in `ate-system`, with the keys `access-key-id` and `secret-access-key`.

For AWS S3:

1. Give the IAM role of the nodes access to the bucket.
2. Allow IMDSv2 on the nodes, with a hop limit of 2. A pod needs the second hop to reach the role.
3. Set `runtime.storage.profile: aws`, `bucket` and `region`. Do not set `endpoint`.

With `aws`, there is no access key and no Secret. The AWS profile is tested by render only. It was not run on AWS.

## Test an agent without a model

A model server makes a test of an agent slow and costly, and its answers change from run to run. The model gateway has a mock model for tests. The mock answers every call at once with a fixed answer for the type of the agent. It calls no model server. For pr-agent, the answer is a review with no findings. pr-agent posts it as "No major issues detected".

With the mock, a test runs the real path of the agent. Only the model is replaced:

1. GitLab sends the webhook, and the shim checks it.
2. If the actor is suspended, the router resumes it, and the actor restores its snapshot.
3. pr-agent reads the merge request from GitLab through the egress proxy.
4. pr-agent calls the model through the egress proxy. The egress proxy adds the gateway key, and the mock answers.
5. pr-agent posts its comment.
6. With `idleSuspend.enabled`, the actor is suspended again after it has been idle.

Use the mock to:

- verify a new release of Agent Substrate, pr-agent or these charts before it meets a real model;
- verify the webhook, the egress rules and the credentials of a new cluster;
- measure the resume and suspend times, with no model time in them;
- fill and check the dashboards;
- send many reviews at once, with no load on a model server.

The mock does not test the model. It does not show the quality of a review, the use of tokens, or a slow call or a timeout. It does not test the chunks of a large merge request. Only `/review` reads the answer as a review. `/ask` posts the answer as text. Other commands may fail to read it, but the actor still runs.

The gateway needs External Secrets in the cluster: it makes its key with a `Password` generator.

### Turn it on

The YAML below shows fields of one entry of `agents`. A test agent that has only the mock:

```yaml
model: openai/mock
modelGateway:
  enabled: true
```

An agent with a real model and the mock beside it:

```yaml
model: openai/qwen3-coder:30b
modelGateway:
  enabled: true
  routes:
    - {name: qwen3-coder:30b, provider: ollama, url: http://ollama.example.test:11434}
```

### Pick the mock

The agent uses its `model` for every review. With a real model beside the mock, you can pick the mock for one review. Comment this on the merge request:

```
/review --config.model=openai/mock
```

A file cannot pick the mock. pr-agent applies the `model` of the chart after the `.pr_agent.toml` files, so the chart wins. For a project where every review uses the mock, add a second agent with `model: openai/mock`, and give that project the webhook of the second agent.

The gateway serves only the models of `routes` and `mock`. A comment cannot pick a model that the gateway does not serve.

The gateway, its routes and its limits are in [Model gateway](#model-gateway).

### Scripted mock models

The mock ends each turn with one fixed answer, so it cannot test an agent that calls tools, such as OpenCode. A scripted mock model replays a script instead. Each answer is the next step: a call of a tool that the agent offers, or a text that ends the turn. The step is the number of answers since the last user message, so each new message starts the script again. The stack serves only the built-in scripts. To write your own, install the model-gateway chart by hand and set `scriptedMocks`:

```yaml
scriptedMocks:
  mock-analysis:
    delaySeconds: 0
    steps:
      - {tool: echo, args: {message: hello from the mock}}
      - {say: "The MCP server answered: {result}"}
```

- `tool` names a tool that the agent offers. An agent may put a prefix before the name of an MCP tool, so a name that ends with `_echo` or `-echo` also matches. If no offered tool matches, the answer is a text that lists the offered tools.
- In every string of a step, the tool arguments included, `{url}` is the first http or https URL of the last user message. It takes no shell characters, so a user message cannot add a command to a step. `{result}` is the result of the last tool call, cut to 2000 characters. It is not cleaned, so do not put it into a shell command.
- A script name has only letters, digits, `.`, `_` and `-`.
- `delaySeconds` waits before each answer, so a test can send a message or stop a turn while it runs.
- A request that offers no tool gets the text of `title`, or `Scripted mock`. OpenCode sends such a request to name a new session.

With `mock.enabled`, the gateway also serves the scripted mocks of the agent type, from `charts/services/model-gateway/files/scripts/<agentType>.yaml`. The keys of a script in `scriptedMocks` with the same name win. For `opencode` there are two, one for each profile:

- `mock-plan` calls `execute` with `return await tools.mock.echo({message: "hello from the mock"})`, then says the answer of the MCP server.
- `mock-build` does the same, then clones the URL of the message with `git`, waiting 2 seconds before each answer.

OpenCode gives MCP tools to the model only inside its tool `execute`, as `tools.<server>.<tool>`, so the scripts call the MCP server named `mock`. For `opencode`, the mock model `mock` answers a fixed text, for a load test.

The handler is `charts/services/model-gateway/files/scripted_mock.py`. It uses the custom provider of LiteLLM, so it runs in the gateway and needs no service of its own. It answers calls with and without streaming. Like the mock, it does not test the model: not the choice of tools, not long contexts and not the speed of a real model.

### Mock MCP server

`charts/services/mock-mcp` runs the image `mock-mcp`, the MCP reference server `server-everything`, in the namespace of an agent. An agent reaches it at `http://mock-mcp.<namespace>.svc:3001/mcp`. It has test tools such as `echo`, so a scripted mock model can call an MCP tool from end to end. Its NetworkPolicy admits only the egress gateway of Agent Substrate, which carries the calls of the actor.

## OpenCode agents

An agent of type `opencode` runs OpenCode on Agent Substrate, one actor for each user. The user opens `https://<name>.<baseHost>`, logs in with oauth2-proxy, and runs sessions in the OpenCode web UI. A suspended actor wakes when the user loads the page or sends a message.

For each entry of `opencode.users`, the chart renders:

- one actor with its egress policy, through `substrate-actor`. The actor reaches the model gateway, the mock MCP server (with `opencode.mockMcp.enabled`), `opencode.objectStoreUrl` and the connectors of the user, and nothing else;
- one Traefik route on the host of the user: a ForwardAuth to oauth2-proxy that lets only that user through (`allowed_emails` or `allowed_groups`), then a headers Middleware that replaces `ate-target-actor` with the actor of the user, to the session gate.

For the agent, it renders the session gate, the model gateway, the mock MCP server and idle suspend in busy-probe mode. Only the identity of the session gate goes on the router allow-list, so nothing else reaches an actor.

See [examples/opencode.yaml](examples/opencode.yaml). The fields are in [docs/agent-values.md](docs/agent-values.md#opencode-only).

A connector is a named set of https endpoints with its credential. The egress proxy sends the token of the Secret, so no actor and no snapshot holds it. `{user}` in `secretName` is the name of the user, so a merge request is opened as that user. A connector name is a valid identifier, because OpenCode calls an MCP server by it. A change of a user or a connector is a pull request to the values.

#### Env vars

`connectors.<name>.env` sets env vars in each actor that uses the connector. `users[].env` sets them in the actor of one user. Use it for the author of a commit:

```yaml
users:
  - name: ann
    email: ann@example.test
    connectors: [gitlab]
    env:
      GIT_AUTHOR_NAME: Ann Example
      GIT_AUTHOR_EMAIL: ann@example.test
      GIT_COMMITTER_NAME: Ann Example
      GIT_COMMITTER_EMAIL: ann@example.test
```

- Do not put a secret in `env`. A credential stays in the egress proxy, so use `credential` or `credentials`.
- A name can come from one source only. The chart refuses a name that two connectors of a user set, or a connector and the user. It also refuses a name that the chart sets itself.
- No actor can set `GIT_CONFIG_*`, a proxy variable, or a variable that turns off TLS checks or replaces the OpenCode config or password.

#### Git over https

The egress proxy replaces a header only when the request carries it. An API client sends its own header, but `git` does not send an `Authorization` header before the server answers 401. So a connector with `git: true` makes the chart set `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>` in the actor. They give git `http.<url>.extraHeader` with the value `Authorization: placeholder` for the host and port of each URL of the connector. The proxy swaps the placeholder for the credential. The chart sets this config only for a connector that has a credential on the `Authorization` header, and it refuses `git: true` without one.

A server such as GitLab takes `Basic` on `Authorization` for git over https and answers 401 to `Bearer`. It takes `PRIVATE-TOKEN` or `Bearer` for its API. Use `credentials` to send both from one host. `credentials` is a list of 1 to 16 entries. Each entry has the shape of `credential`: `secretName`, `key`, `header` and `prefix`.

```yaml
connectors:
  gitlab:
    git: true
    urls: [https://git.example.test]
    credentials:
      - {secretName: "gitlab-git-{user}", key: basic}
      - {secretName: "gitlab-{user}", key: token, header: PRIVATE-TOKEN, prefix: ""}
    env:
      GITLAB_HOST: git.example.test
      GITLAB_TOKEN: placeholder
```

- Use `credentials` or `credential`, not both. A header name must not appear twice in a list, in any letter case. The chart refuses a connector that breaks this.
- On the `Authorization` header of a git connector the default prefix is `Basic `. For every other case it is `Bearer `. Set `prefix: ""` for a header such as `PRIVATE-TOKEN` that takes the bare token.
- The Secret of the `Authorization` entry holds `base64(oauth2:<token>)` as its value, with no newline: `printf 'oauth2:%s' "$TOKEN" | base64 -w0`. The proxy sends `Basic ` and that value.
- The proxy replaces a header only when the actor sends it. The chart sets the placeholder for `Authorization` only. A client of the API must send its own placeholder in `PRIVATE-TOKEN`. `glab` sends a personal access token in `PRIVATE-TOKEN`, so for `glab` set `GITLAB_TOKEN: placeholder` and `GITLAB_HOST` to the connector host in `env`, as above. Do not set `GLAB_IS_OAUTH2`, because it makes `glab` send `Authorization` instead. For `curl`, use `-H 'PRIVATE-TOKEN: placeholder'`.
- The egress rule and the git config use the host and the port of the URL, and nothing else. A port other than 443 stays in both.
- A connector name uses letters, digits and `_`, as in `^[A-Za-z_][A-Za-z0-9_]*$`. A hyphen is not allowed.
- Connectors use https only. Do not use an http URL: a credential over http travels in clear text, and the schema refuses it.

##### Prerequisites of a connector host

1. The name of the host must resolve in cluster DNS. Agent Substrate answers the DNS of an actor only for names that match an egress rule, through the resolvers of the cluster.
2. The egress gateway checks the server certificate against public roots only. If the server has a certificate from a private CA, set `runtime.trust.originRoots.configMap`. The ConfigMap is in `ate-system` and holds the public roots and your CA.
3. Do not use `tls_passthrough` for a connector host. The proxy cannot read the request, so it cannot inject a credential.

Before you install it:

1. Install oauth2-proxy with your OIDC provider. Set its cookie domain to `.<baseHost>`, so one login covers every user host.
2. If a user with no session must see the sign-in page, add a Middleware in the namespace of the agent that sends a 401 answer there. Name it in `opencode.access.signInMiddlewares`. Only page loads use it, so a background request of an old tab cannot break a sign-in.
3. Verify that the namespace of the agent has the label `ate.dev/api-access=true`. The session gate reads the state of each actor from ate-api-server.
4. For each connector with a credential, make its Secret in the namespace of the agent.

The chart pins the OpenCode and session gate images. Set `images.opencodeAgent` and `images.sessionGate` to use your own.

The gate reaches every actor that the router serves, and trusts `ate-target-actor`. Any route that reaches the gate can therefore name any actor. If Traefik allows cross-namespace references (`providers.kubernetesCRD.allowCrossNamespace`), a route in another namespace can point at the gate with its own header and skip the login. Keep the option off, and put the sign-in Middleware in the namespace of the agent. If you must turn it on, control who can make an IngressRoute in any namespace.

OpenCode always asks for a password. The chart generates it. It is not a secret: the route and the idle suspend send it, and only the session gate reaches an actor. The UI of OpenCode uses absolute paths, so each user needs a host, not a path.

What it cannot do: a user or a connector cannot be added from the chat, and a suspended agent shows no sleeping page. An actor runs in gVisor with no Docker inside, so a test that needs containers cannot run in a session.

Each user has an actor and a template of its own, because `substrate-actor` registers one template for each actor. Each template has its own golden snapshot.

## Test an OpenCode agent without a model

With `modelGateway.enabled` and the mock on, the gateway of an opencode agent serves the mock `mock` (a fixed text, for a load test) and the scripted mocks `mock-plan` and `mock-build`. Set `opencode.mockMcp.enabled` as well: the scripts call the MCP server `mock` from the `execute` tool of OpenCode. See [Scripted mock models](#scripted-mock-models).

```yaml
model: openai/mock-plan
modelGateway:
  enabled: true
opencode:
  mockMcp:
    enabled: true
```

1. Open the host of the user, and log in.
2. Start a session, and send any message. The tool call `execute` runs `tools.mock.echo`, and the answer quotes the mock MCP server.
3. Pick the model `mock-build`, and send a message with the URL of a repository. The agent calls the MCP server, then clones the repository through the egress proxy.
4. Leave the tab open. Verify that the actor is suspended after `idleSuspend.idleMinutes`, and stays suspended.
5. Send a message. Verify that the actor resumes, and that the session is still there.

The mocks do not test the model: not the choice of tools, not a long context and not the speed of a real model.

## Task agents

An agent of type `task` works on tickets of one repo. Each task has its own actor, which lives from the start of the task to its end. [task.yaml](examples/task.yaml) is an example, and [docs/agent-values.md](docs/agent-values.md#task-only) lists the values.

The agent is not trusted. These rules hold also when a ticket or a file takes over the session:

- The actor holds no credential. It reaches only the [access proxy](#access-proxy), which reads one repo, your package paths and one model. It cannot push.
- The chart makes the actor template and no actor. A pipeline makes one actor and one [task record](#task-record) for each task.
- No snapshot is shared. Each actor starts from the image and clones the repo at the commit in its own name.
- [Idle suspend](#actors-of-tasks) stops an actor when its record is gone, has expired or names another actor. It also stops an actor that is awake for `maxActiveMinutes`. You cannot turn it off.
- An actor can answer 503 with `Retry-After` for a short time after its first start. A client must send the request again.
- The three pipeline accounts have separate rights. The chart refuses one account for two uses. None of them can forward a port in the namespace of the control plane, so they call `kubectl-ate` with `--endpoint dns:///api.<control plane namespace>.svc:443`.

To add one:

1. Make a hosted Python repository (for another stack, a generic one), a deploy token with only `read_repository` and an account that can only read the packages.
2. In the namespace of the instance, make the Secrets of `task.git`, `task.packages` and the model.
3. In `task.modelTo`, name the model server. The gateway reaches no other address.
4. In `task.accounts`, name the ServiceAccounts of the runners. Label the namespaces of the start and the clean-up runner with `ate.dev/api-access=true`. Do not set this label on the namespace of the publish runner. In `task.publishFrom`, name the Pods of the publisher. If you change the start or the clean-up account later, the old one keeps the role `editor` in Agent Substrate until you remove it. See "Correct an access policy" in the README of kube-agent-substrate.
5. Point the DNS name `*.<baseHost>` at your ingress, with a certificate for it.

For a repo in C#, TypeScript or Java, set `task.stack` to `dotnet`, `node` or `java`. In `task.packages.paths`, set one path: the directory of the [package archives](#package-archives) of this instance in a generic store.

The pipeline reads what it needs to make an actor from the ConfigMap `<key>-task`: `template`, `egress-policy.yaml`, `image` and `model`.

Only the person of `webUser` reaches the web address of a task. See [Task gate](#task-gate).

### Read-only reviews

A task instance can also register a separate template for [read-only reviews](docs/review.md).
A trusted job supplies one snapshot and starts one actor per role and attempt.
The review actor can reach only the review endpoint of the model gateway through the access proxy.
The feature is off unless you supply a review policy and a separate runner account.

### Planning roles

`task-tools planner` and `task-tools architect` run the [planning roles](docs/planning.md) as separate read-only jobs. They use the actor and the model route of the reviews. No pipeline runs them yet.

### Handoffs

`task-tools handoff` validates a plan and a decision against approved sources and makes a [handoff](docs/handoff.md) from them. No pipeline runs it yet.

## Session gate

The router of Agent Substrate wakes a suspended actor on every request. An open OpenCode tab polls `GET /api/info` every 10 seconds, polls `GET /api/experimental/automation` every 30 seconds and reconnects its event stream 1 second after it breaks, so it wakes the actor again within seconds of a suspend. `charts/services/session-gate` fixes this until upstream can tell keepalives from real traffic (agent-substrate/substrate#465).

The gate sits between the ingress and atenet-router. For each request, it reads the header `ate-target-actor` (`<atespace>/<actor>`). If the actor is suspended and the request is one of `held`, the gate answers 503 and does not forward it. Every other request goes to the router, so a page load or a message wakes the actor. The UI keeps its input open while the gate answers 503. An unknown actor, or a failed lookup, is forwarded.

The gate reads the state from ate-api-server (`GetActor`) and caches a suspended state for `cacheSeconds`. It never caches a running state: a stale "running" would let the reconnect after a suspend through. The gate keeps no session state and does no login. The ingress authenticates the user and sets `ate-target-actor`.

The gate removes `Cookie` from every request and `Set-Cookie` from the headers of every final answer, an upgrade included. The login cookie of oauth2-proxy is valid on the host of every user, so an actor must not read it. The actor still serves the web UI, so its pages can still run scripts in the browser of the user.

An agent of type `opencode` does steps 2 to 5 for you. To install it by hand:

1. Install the chart in a namespace with the label `ate.dev/api-access=true`. The NetworkPolicy of ate-api-server admits only such namespaces.
2. Add `spiffe://cluster.local/ns/<namespace>/sa/<name>` to the router's `ingressAllowedSPIFFEIDs`. The gate connects with the pod certificate of its ServiceAccount, and reads the file again on each connection, so a rotated certificate is used.
3. Grant `user:system:serviceaccount:<namespace>:<name>` the `viewer` role in the atespace of each actor, with `accessBindings` of the registration chart. If the gate is not in the namespace of the registration account, name it in `accessBindings` of the operator release too, or the operator fails.
4. Set `allowFrom` to your ingress. The gate holds the identity that the router admits, so only the ingress must reach it.
5. Point the ingress route of each user at `http://<name>.<namespace>.svc:8080`, with a headers middleware that sets `ate-target-actor`. The middleware must replace any `ate-target-actor` that the client sends (Traefik `customRequestHeaders` does). The gate trusts this header, so a route without the middleware lets a client pick any actor.

| Value | Default | Meaning |
|---|---|---|
| `router` | `atenet-router.ate-system.svc:443` | The address of the router. The host is the name on its certificate. |
| `api` | `api.ate-system.svc:443` | The address of ate-api-server. The host is the audience of the token. |
| `held` | `GET /api/event`, `GET /api/info`, `GET /api/experimental/automation`, `GET /api/config`, `GET /api/session/active`, `GET /api/session` | The requests that a suspended actor does not get, as `METHOD /path`. The UI reads `/api/config` again when the event stream breaks. The last two are the busy probe of `substrate-idle-suspend`. A tab that goes back to the session list without a reload gets 503 from a suspended actor. Opening a session or sending a message wakes it. |
| `cacheSeconds` | `5` | How long a suspended state is cached. |
| `allowFrom` | Traefik in the namespace `traefik` | The only senders that reach the gate. |
| `routes` | none | One route for each user: `users` (`name`, `host`, `actor`, and `email` or `group`), `forwardAuthUrl`, `middlewares`, `signInMiddlewares`, `entryPoints`, `tlsSecretName` and `headers`. |

A message wakes the actor in about 1 second. On a worker that has not unpacked the image yet, the resume can take longer than the router waits, and the router answers 503. The UI keeps the text, and the user sends it again.

## Task record

Each task of the agent type `task` has one `AgentTask` (`bbaliyan.github.io/v1alpha1`) in the namespace of its instance. The chart `charts/runtime/agent-task` installs the kind. Install it once for each cluster. There is no controller.

- The name is the task ID: `t` and 12 hex digits.
- The record says who may open the task (`webUser`), which actor it has (`actorUID`, `baseCommit`), when it ends (`expiresAt`), and facts for the audit.
- All fields of `spec` are required, and the API server refuses each change of `spec`. Labels and annotations can change. To close a task, delete its record.
- `expiresAt` is in UTC and has the form `YYYY-MM-DDTHH:MM:SSZ`.

When you remove the last task instance, its Application goes too, but the CRD and the records stay: Argo CD does not delete a CRD with its Application. To delete both, run `kubectl delete crd agenttasks.bbaliyan.github.io`. This deletes the records of all namespaces.

`make test-integration-agent-task` verifies on kind that the API server refuses a bad record, a missing field and an update.

## Task gate

`charts/services/task-gate` gives each task its own address, `https://<task ID>.<baseHost>`. It runs the image `session-gate` with the argument `task`. The gate serves the OpenCode web UI from its own image. The actor supplies only data, so an actor that runs hostile code cannot run a script in the browser of the user.

| Port | Who may call it | What it answers |
|---|---|---|
| 8080 | The ingress, `allowFrom.web` | The web UI, and the API requests that a session needs. The list is in `images/session-gate/task_paths.go`. |
| 8081 | The publisher, `allowFrom.publish` | `GET /tasks/<task ID>/bundle`: the file `.task/bundle` of the actor, up to 64 MiB. |
| 8082 | Idle suspend, `allowFrom.probe` | The two busy probes of OpenCode, for an actor that runs. |
| 8083 | The kubelet | Readiness: 200 while the task records are up to date. The Service does not have this port. |

For each request on port 8080, the gate finds the task by the host and reads its [task record](#task-record). It forwards the request only if all of these are true:

- The record exists and `expiresAt` is in the future.
- The verified login (`access.userHeader`) is equal to `webUser`.
- The method and the path are on the list.
- The browser says that the page of the same task sent the request.
- The control plane reports a state that the gate knows, and the actor has the UID of the record.

If a check fails, or its answer is not known, the gate refuses the request.

The gate watches the records and lists them again every 5 seconds. If the last good list is older than 15 seconds, the gate refuses all tasks and is not ready. It looks at the record again as the last step before it forwards a request. When a task closes or expires, its open streams end in seconds.

These limits remain:

- If the watch hangs, the gate can forward a request to a running actor for up to 15 seconds after its task closed. Before the gate wakes an actor, it reads the record from the API server.
- If an actor is suspended between the state check and the forward, the request can wake it again. Port 8082 has this limit too. Idle suspend sends its probe before its suspend, in one process, so its own probe cannot do this.
- The publisher can read the bundle of every open task of the instance.
- The page is static and holds no data. The service worker of the UI keeps it in the browser, so it can load for a closed task, or for another user of the same browser profile. The gate still refuses every API request.
- The web address must use port 443. The gate does not know a host with a port.

The chart runs one pod, and a rollout stops the old pod first. The gate keeps in memory which actor wakes, so two pods would refuse some requests of a page that loads. A restart ends the open streams and stops the web address for some seconds. The UI connects again.

A body can have 32 MiB, attachments included. The gate refuses every WebSocket. These parts of the UI do not work: the terminal, the artifact preview, the UI of plugins, goals, and undo, fork and revert.

A link in an answer does not open. The menu of the browser and a copied address can still send what the address holds, so look at the address first.

On a slow connection, a first message that is sent before the page has loaded fully can hang at "Starting session": reload the page and send it again (a fault of the OpenCode UI, also in 2.6.7).

An agent of type `task` does steps 1, 3, 4 and 6 for you. To install it by hand:

1. Install the chart [agent-task](#task-record) once for each cluster.
2. Set the label `ate.dev/api-access=true` on the namespace of the instance. The NetworkPolicy of ate-api-server admits only such namespaces.
3. Add `spiffe://cluster.local/ns/<namespace>/sa/<name>` to the router's `ingressAllowedSPIFFEIDs`.
4. Grant `user:system:serviceaccount:<namespace>:<name>` the `viewer` role in the atespace, with `accessBindings` of the registration chart.
5. Make a DNS record and a certificate for `*.<baseHost>`. Use a domain that has no other application.
6. Set `image` to the published image with its digest, and set `atespace`, `baseHost`, `access.forwardAuthUrl` and `allowFrom`, then install the chart in the namespace of the records.

The gate trusts `access.userHeader`. The name must start with `X-` or `Remote-`, so it is no header that the actor gets. Admit only the ingress in `allowFrom.web`. Traefik replaces or removes this header on each request.

The actor must start OpenCode in `/workspace/repo`, because the path of the bundle is relative to that directory.

`make test-task-gate` tests the gate in Chromium against OpenCode and a hostile actor. `make test-integration-task-gate` verifies on kind the user header, the senders of each port and the Role of the gate.

## Webhook and pipeline route

Set `webhook` on a pr-agent instance to run the shim. `webhook.ingressRoute` adds a Traefik route for a GitLab outside the cluster. `webhook.pipeline` adds the route `/pipeline`, where a CI job asks for a review with a GitLab ID token. Its path is fixed. See [docs/agent-values.md](docs/agent-values.md#pr-agent-only).

## Who can call the shim

The shim has a NetworkPolicy that denies incoming traffic, except to its port from the senders in `webhook.allowFrom`. Each entry is a `from` entry of a NetworkPolicy. An agent with a `webhook` must list at least one sender, or the parent chart does not render.

The chart refuses an empty selector and a CIDR that ends in `/0`, because they allow every sender. It cannot find every broad entry. For example, a `DoesNotExist` expression or two large CIDRs can also allow almost everything. Read your list.

List each sender that you use:

| Sender | Entry |
|---|---|
| GitLab in the cluster | The GitLab pods that send webhooks. With the GitLab Helm chart, list the Sidekiq and the web service pods. |
| `webhook.ingressRoute`, or another ingress or gateway | The pods of that controller. An external GitLab and a CI job that calls the route need only this entry. |
| A CI job that calls the Service of the shim | The pods of the CI jobs. |

Put `namespaceSelector` and `podSelector` in one entry, so only those pods of that namespace match:

```yaml
webhook:
  allowFrom:
    - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: traefik}}
      podSelector: {matchLabels: {app.kubernetes.io/name: traefik}}
```

What the policy does not do:

- Network policies add up. Another policy in the namespace that selects the shim can allow more senders.
- A NetworkPolicy does not block the node of the shim. This includes the pods on the host network of that node.
- If you list an ingress controller, everyone who can reach the route can call the shim. Then only the webhook secret and, for the pipeline route, the job token protect it.

Also:

- Probes need no entry. They come from the node of the shim.
- Prometheus needs no entry. With `metricsCollector.enabled`, the chart adds the metrics port for the Prometheus in the namespace `prometheus`.
- The registration and idle suspend Jobs do not call the shim.
- Your CNI must enforce NetworkPolicy. Without that, the policy has no effect.
- On some CNIs, such as Cilium, an `ipBlock` matches no pod and no node. Use selectors for pods. A controller on the host network can need a policy of your CNI.

## A lost review request

GitLab waits 10 seconds for the answer to a webhook and never sends it again. The wake of a suspended agent takes about 1 second, but 15 to 25 seconds when the node has dropped the image of the agent. So the shim answers GitLab with 202 as soon as the token is right. Then it delivers the request and tries again up to `webhook.retries` times. In GitLab, a 202 means only that the shim has the request.

A CI job that calls the pipeline route does not have this limit. It waits for the agent and gets its answer.

If every try fails, the request is lost. The access log has a line with the final status. With `metricsCollector.enabled`, the shim also has a metric and a ServiceMonitor. This expression finds a lost request:

```
sum by (namespace, service) (increase(envoy_http_downstream_rq_xx{envoy_http_conn_manager_prefix="delivery", envoy_response_code_class!="2"}[15m])) > 0
```

To get the review, write the comment again.

An update of the shim gives the old pod 60 seconds to deliver what it accepted. A shim that is killed loses what it did not deliver yet.

## Webhook access log

The shim writes one JSON line to stdout for each request, but not for the probes. The line of an accepted webhook comes when its delivery ends, with the final status. A line holds the time, the method, the route (`webhook` or `pipeline`), the path without the query, the status, the Envoy response flags, the duration in milliseconds, the number of tries, the router address, and the headers `X-Gitlab-Event` and `X-Gitlab-Event-UUID`. It never holds `X-Gitlab-Token` or an auth header. To turn it off, set `webhook.accessLog.enabled: false`.

## Names

For an agent named `reviewer`, the Applications are `reviewer`, `reviewer-actor`, `reviewer-registration`, `reviewer-idle-suspend`, `reviewer-webhook`, `reviewer-metrics` and `reviewer-model-gateway`. The service accounts are `reviewer-registration`, `reviewer-idle-suspend` and `reviewer-webhook`.

The metrics collector and the model gateway use fixed resource names in their namespace, so each agent needs its own namespace.

## Deployment accounts

By default, Argo CD deploys everything with the account of its controller, which can do anything in the cluster. With [application sync impersonation](https://argo-cd.readthedocs.io/en/stable/operator-manual/app-sync-using-impersonation/), it deploys the Applications of an agent with the account `<agent>-deployer` in `argocd`. Kubernetes then enforces what they can make. The feature is beta in Argo CD.

To turn it on, set these keys in the ConfigMap `argocd-cm`:

```yaml
application.sync.impersonation.enabled: "true"
application.sync.impersonation.enforced: "false"
```

The charts need no other change: each agent project names the account for every destination. With `enforced: "false"`, a project that names no account keeps the account of the controller. With the default, `"true"`, the sync of every such project fails.

The account can do this:

- In the namespace of the agent: manage the kinds that the charts of an agent make, Traefik routes and Middlewares included. It cannot read or write a Secret. It cannot make a Role, except for the two Roles of a task agent that read the task records.
- In the namespace of the control plane: delete the two Roles, and their bindings, that an earlier version made for the agent. It can make and change nothing there.

RBAC says nothing about what an object holds. Five [ValidatingAdmissionPolicies](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/) limit what the account writes:

- For a task agent, two more policies. Roles: only those of the task gate and of idle suspend in its own namespace, with no other rule than reading the task records. Bindings: only to these two, and only for service accounts of the namespace of the agent.
- Traefik routes: only `Host` with the host of `webhook.ingressRoute`, or of a user of an opencode agent, or of the tasks of a task agent, on their entry points, to Services of the namespace of the agent. A route has no priority and no TLS setting other than the name of a Secret. The route of the webhook has no Middleware. The route of a user has only the Middlewares of `opencode.access.middlewares` and the two of that user. An agent without these hosts can make no route.
- Traefik Middlewares: only the two of each user. One is a ForwardAuth to `opencode.access.forwardAuthUrl`. The other sets only `ate-target-actor` and `Authorization`.
- Services: only `ClusterIP`, with no external IP.
- ServiceMonitors: only Services of their own namespace, with no credential, proxy or change of the target address.
- NetworkPolicies: only those of the shim, the metrics collector, the model gateway, the session gate and the mock MCP server. Each one selects only the Pods that have its own name, covers only incoming traffic and allows it only from named senders. It does not limit outgoing traffic. For a task agent they are those of the access proxy, the task gate and the model gateway, and the last one must also limit where the gateway connects. The account can still change the senders in them, or delete them.

**You must also enforce a Pod Security level on the namespace of each agent.** The account makes Deployments and Jobs there. Without this, a Pod can be privileged or mount the disk of its node, and that gives control of the cluster. The Pods of the charts pass the strictest level:

```yaml
metadata:
  labels:
    pod-security.kubernetes.io/enforce: restricted
```

This limits the Applications of the agent, and a person whose rights in Argo CD end at the project of the agent. It does not limit the other Applications of the stack. They keep the account of the controller, and the install account in the control plane namespace is `cluster-admin`. A person who can change a source repository at the revision that you pin can change those too.

What stays open. This list holds what we found. It is not a proof that nothing else is open.

- The account makes Deployments and Jobs in the namespace of the agent. A Pod there can mount any Secret of that namespace.
- The account makes ExternalSecrets. A `ClusterSecretStore` without [namespace conditions](https://external-secrets.io/latest/api/clustersecretstore/) serves them too. Give each store the namespaces that can use it.
- The policies trust the host in `webhook.ingressRoute.host`. If another application serves that host, the route of the agent competes with it.
- No policy limits what a Pod of the agent connects to. Limit that with NetworkPolicies.
- A ServiceMonitor can keep the labels that its target sends (`honorLabels`) or rewrite them (`metricRelabelings`). An agent can then send series that look like those of another application. Prometheus also follows a redirect of its target to another HTTP address.
- The account makes ConfigMaps. A component that reads labelled ConfigMaps of every namespace, such as a Grafana sidecar, reads these too. Limit it to the namespaces that you trust.

## Fallback models

Set `fallbackModels` on an agent to a list of model names. If a call to `model` fails or runs past `modelTimeoutSeconds`, pr-agent tries the next one in the list. The models share one model server, so each must start with the same prefix as `model`. A fallback model on another server is not supported. With `fallbackModels` set, the actor does not retry the failed model: a call that runs past `modelTimeoutSeconds` (default 300) goes to the next model at once, and a refused connection is retried once. Without `fallbackModels`, pr-agent retries the same model. Each instance can override this with `retrySameModelOnTimeout` (true or false), `modelRetries` (0 to 10) and `modelTimeoutSeconds`.

```yaml
model: ollama/qwen3-coder:30b
fallbackModels: [ollama/qwen3:8b]
```

A fallback model can have a longer or shorter context than the main model. Give each such model its own context length in `modelContextLengths`, in tokens. pr-agent then sizes each call for the model that it calls. A model that is not in the list gets `contextLength`. A model that pr-agent already knows keeps the length that pr-agent has for it. No model gets more than the largest length that you set. The context length covers the input and the answer. pr-agent keeps only 1000 to 1500 tokens of it free for the answer.

```yaml
model: openai/large-model
fallbackModels: [openai/small-model]
contextLength: 32000
modelContextLengths:
  openai/large-model: 128000
```

## Model gateway

Set `modelGateway.enabled` on an agent to run a LiteLLM proxy in the namespace of the agent. The agent then calls the gateway, and the gateway calls the model servers. The gateway also serves the model `mock`. See [Test an agent without a model](#test-an-agent-without-a-model). To leave the mock out, set `modelGateway.mock.enabled` to `false`.

The chart sets `modelEndpoint` and `modelApiKeySecret` of the agent, so omit both. It makes the key of the gateway once, inside the cluster, in the Secret `model-gateway`. `model` and each of `fallbackModels` start with `openai/`. The name after the prefix must be a route or `mock`. A name that the gateway does not serve fails the render.

```yaml
model: openai/qwen3-coder:30b
modelGateway:
  enabled: true
  routes:
    - {name: qwen3-coder:30b, provider: ollama, url: http://ollama.example.test:11434}
```

A route can go to a server with an OpenAI-compatible API, with a key and a private CA:

```yaml
model: openai/large
fallbackModels: [openai/small]
modelGateway:
  enabled: true
  routes:
    - {name: large, provider: openai, url: https://llm.example.test/v1, apiKeySecret: {name: llm-key, key: token}}
    - {name: small, provider: openai, url: https://llm.example.test/v1, apiKeySecret: {name: llm-key, key: token}}
  trustedCaPem: |
    -----BEGIN CERTIFICATE-----
    ...
```

- A route takes `name`, `provider` (`ollama` or `openai`), `url`, and optionally `model` (the model id on the server, by default `name`) and `apiKeySecret`.
- The Secret of a route is in the namespace of the agent. You make it.
- The gateway trusts the public roots and `trustedCaPem`. The agent calls the gateway over http, so an https route does not need `egressTrustBundle`.
- The gateway ends a call to a model server after `modelTimeoutSeconds` minus 10 seconds. The server then stops its work. `modelGateway.timeoutSeconds` sets another limit. It must be below `modelTimeoutSeconds`. An OpenCode agent has no `modelTimeoutSeconds` field, so its limit is 290 seconds by default and 299 at most.
- LiteLLM does not end its call when its client gives up. Without this limit, a retry of pr-agent would wait behind the call that it gave up on.
- With `modelStreaming`, the limit is the longest gap between two chunks, not the whole call.
- The gateway retries nothing, because pr-agent retries by itself.
- The gateway uses about 1 GiB of memory, and each agent with the gateway runs its own.

### Clients that are not trusted

A gateway behind the [access proxy](#access-proxy) needs these values. The agent type `task` sets them. [task.yaml](tests/values/model-gateway/task.yaml) is an example.

- `untrustedClients: true` makes the gateway take only the fields of a chat completion, and refuse any other field with a 400. Without it, LiteLLM takes an `api_key` and `extra_headers` from the body and sends them to the model server. It also refuses a file or an image by its address: LiteLLM fetches it, and the name in the address can carry data to a DNS server. Text and images as `data:` URLs pass. A tool must have the type `function`, because a model server can run other tools itself and call an address in them. The gateway prints one JSON line for each answer, with the user, the model and the tokens. A client cannot turn that line off. It needs `allowFrom` and `allowTo`.
- `allowFrom` must name the pods of the access proxy. The default is the egress gateway of Agent Substrate, which would let the actors go round the proxy, so the chart does not render without this value.
- `allowTo` lists the only addresses that the gateway can reach, as `to` entries of a NetworkPolicy. It still holds if a client finds another way to make LiteLLM connect. `allowDnsTo` is the DNS server of the cluster.
- `mock.enabled: false`, and one entry in `routes`. Then the actors have one model.

## Access proxy

An egress rule of Agent Substrate names a host and a port. It cannot limit an actor to one repo or to reads. `charts/services/access-proxy` closes that gap for actors that are not trusted. It is an Envoy with a static config, one for each instance. The egress policy of the actor allows only this proxy.

For each request, the proxy does these steps in this order:

1. It verifies the token that Agent Substrate puts in `Authorization` (`actorJwt` of the `substrate-actor` chart): the signature, the issuer, the audience, the expiry and the atespace of the actor.
2. It compares the method and the complete path, the query included, with the list below. Any other request gets a 403, and so does a `GET` or `HEAD` with a body.
3. It removes every header that the clients do not need. A credential that someone planted in a header or a cookie goes no further.
4. It adds the credential of the server.

| Server | Requests |
|---|---|
| Git | The two requests of a clone or fetch, for one project. No push and no Git LFS. |
| Model gateway | `POST /v1/chat/completions` and `GET /v1/models` |
| Packages (optional) | `GET` and `HEAD` under each path of `packages.paths`, with no query |

- The path at the proxy is the path at the server. A repo at `https://gitlab.example.test/group/shop.git` is `http://access-proxy.<namespace>.svc.cluster.local/group/shop.git` for the actor. The URL must end in `.git`.
- Use this full host name in the egress policy and in the clients. An actor resolves only the names in its policy, and a shorter name resolves only through the full one.
- The client must send an `Authorization` header with any value on its first request. The gateway of Agent Substrate replaces a header and never adds one.
- A Git or package credential is the base64 form of `<user>:<password>`, in a Secret that you make. For Git, use a deploy token with only `read_repository`. The credential of the model is the key of the gateway. Envoy reads a changed Secret with no restart.
- Use hosted package repositories, not repositories that fetch from another registry. Such a repository sends the name of a package out, and a name can carry data.
- A package path takes letters, digits and `. _ @ + ~ -`. No part can start with a dot. The one escape is the slash in a scoped npm name, `@scope%2fname`.
- The proxy follows no redirect. It gives the answer to the actor, which cannot reach the other host.
- The log has one line for each request: the actor, the route, the method, the path, the status and the size. It holds no query, no header and no credential. The path is what the actor sent, so it can hold any text.
- The cluster must enforce NetworkPolicies. Without that, any pod can connect to the proxy, and a stolen token works.
- The connection from the egress gateway to the proxy is http inside the cluster. Someone who can read the traffic of the cluster can read the token. The token is valid at this proxy only, until 60 seconds after it expires. Envoy allows that time for clocks that differ.

[values.yaml](charts/services/access-proxy/values.yaml) explains each value.

## Shared settings

pr-agent reads the file `.pr_agent.toml` from the default branch of each project. To set defaults for many projects in one place, set `globalSettingsRepo: pr-agent-settings`. Then:

1. Make a project with that name directly in the top-level group.
2. Add `.pr_agent.toml` to its default branch.
3. Give the GitLab user of the token read access to the project. For a private project, that is the Reporter role.

The file then applies to every project of the top-level group, those in subgroups too. The top-level group is the first part of the project path. Each top-level group needs its own settings project.

With `useGroupSettingsFile: true`, a subgroup can have its own settings project with the same name. pr-agent reads the shared file of the top-level group, then the file of the closest subgroup that has one, then the file of the project. A later file wins. The files of other subgroups on the path are not read.

- These are defaults, not rules. A project file or a comment can change many of them.
- A value that the chart sets for the actor, for example the model or the model timeout, wins over a shared file. Some host settings, for example auto approval and the model server address, cannot come from a file.
- A shared file can change what the chart does not set. For example, `extra_instructions` adds text to the prompt of every review in the group, and `gitlab.ignore_user_ids` makes pr-agent ignore users.
- A change to a settings project changes the reviews of every project under its group. Limit who can push to its default branch. With `useGroupSettingsFile`, also limit who can make a project with that name in a subgroup.
- The setting applies to every top-level group that the token can reach. In a group without a settings project, anyone who can make a project with that name there can set the defaults of the whole group. Make the project yourself, or limit who can make projects in the group.
- pr-agent keeps a shared file for 15 minutes, so a change does not apply at once.
- If a shared file is missing, or pr-agent cannot read it, pr-agent goes on without it and the merge request shows nothing. If a shared file is not valid TOML, pr-agent posts a comment about the error on each merge request that the file applies to.

## Long answers

A proxy on the way to the model can close a connection that carries no data. A call that is not streamed carries none until the whole answer is ready. In Envoy, the default limit is 5 minutes. The call then fails, for example with `Connection error`. Set `modelStreaming: true` to stream the answer.

- The model server must send data while it works, its reasoning too. Streaming does not help with a server that is silent for longer than the limit.
- With streaming, `modelTimeoutSeconds` limits the wait for the next data, not the whole call. A server that keeps sending data has no time limit.
- If a stream ends early without an error and without a finish reason, pr-agent keeps the part that it has. The answer can then be incomplete.
- Only `openai/` models can use it.

## Many reviews at once

pr-agent runs each command as a task on the event loop of a worker process, with no queue and no limit. A worker also does some blocking GitLab calls on that loop, so one busy worker answers new webhook calls slowly, and GitLab gives up on a call after 10 seconds. To handle more reviews at once, run more worker processes. pr-agent counts them from the CPUs of the actor, so size the actor with `cpuMillicores` and `memoryBytes` and leave `workers` unset: a 2 CPU actor gets 2 workers and a 4 CPU actor gets 4 (measured in the gVisor sandbox), up to 4. Set `maxWorkers` to raise that ceiling, or `workers` to force a number. Start with about 1 CPU and 1 GiB for each worker, and make the workers (`runtime.workers.cpu` and `memory`) about twice the size of the actor. The metrics carry the id of the worker, so the workers do not overwrite each other (see "Reporting a running command").

## Reporting a running command

pr-agent has counters for commands, tokens and model calls, but no gauge for the commands that run now. With metrics on, the actor reports one: the gauge `pr_agent_commands_in_flight` (OpenTelemetry name `pr_agent.commands_in_flight`, unit `{command}`). It is 1 while a command runs, and 0 when it ends. It has the label `ate_actor`, in the form `<atespace>/<actor name>`, from the resource attribute `OTEL_RESOURCE_ATTRIBUTES`. The chart does not use the template name, because that name is a hash of the template, and the env is part of the template.

The code is an inline patch, `charts/instance/agent/files/pr-agent/actor_patch.py`. The chart puts it in the command of the actor, next to the patch that turns on `keep_base_url`, and not in a derived image. A derived image is one more image to build, sign and pin. The patch wraps `PRAgent.handle_request`, adds 1 and pushes the metrics at once, runs the command, and subtracts 1 and pushes again. If the meter or the push fails, it logs a warning and runs the command. It does nothing when `OTEL__IS_ENABLED` is not `true`. The upstream gap is issue 5125 in The-PR-Agent/pr-agent (an in-flight gauge). Delete the patch when it ships.

Each pr-agent worker process has its own meter, so the actor patch gives each worker its own `service.instance.id`, and the collector chart `pr-agent-metrics` copies it to the label `worker` next to `ate_actor`. The counters and the gauge of an actor are the sum over its workers, and the dashboard and the idle suspend already sum. After a restart of a worker, its old series stays until `metricExpiration`. A suspend in the middle of a command can leave a stale 1. The chart `substrate-idle-suspend` reads the gauge as the signal `busy`, and it stops reading a value as busy after a cap, so `metricExpiration` stays at its default.

## Dashboard

Each agent can bring a simple Grafana dashboard, `Agent: <name>`. Every number follows the time range at the top right, so you can look at the last hour, 30 days or 57 days. It starts on the last 24 hours. Prometheus must keep the data for as long as you want to look back.

Six numbers sit at the top:

- Working right now? shows Busy or Idle.
- Reviews started.
- Commands failed, as a share of the commands that ended. A command that pr-agent skipped does not count. Green is below 5 percent.
- Answered by a fallback model, as a share of all commands. A high value means the main model fails or times out.
- Model calls per review. A review that is cut into chunks shows a higher number.
- Tokens used.

Below them are four sections:

- Activity: Work started, in bars (pr-agent counts a command when it starts), and Busy time, on the same time scale.
- Models and failures: a timeline with one row for each model, which shows when each one answered (a fallback model has its own orange row), and the failed commands over time, with one colour for each command (review, describe, ask). An empty chart means no failures.
- Details: a table of the models that answered, with their role (main or fallback) and their commands, and the tokens read and written by the model.
- Logs: the webhook requests by status, and one line for each request (see "Webhook access log"). Then what pr-agent writes, the actor resume, suspend and checkpoint events of Substrate, and the decisions of the idle suspend job.

The logs come from Loki. Grafana needs a Loki data source, and the log collector must give each line the labels `namespace`, `pod` and `container`. The webhook and idle suspend panels read the namespace of the agent. The pr-agent and actor panels read the namespace of the control plane. The workers are shared, so those two panels show every actor of the install.

The counters need care. After a restart of the collector, a counter comes back as a new series with its old value. So each query first merges the series that differ only in scrape labels, such as `pod`. A bar compares the counter with its value one step before. If the series was not there then, the bar compares with its latest value of the 30 days before. A counter that is lower than before started again, for example after a restart of a worker, and counts its new value. A number reads the growth in the time range with `increase()`. If a series is not there at the start of the range, the number also adds the step from its latest known value to its lowest value in the range. Three cases can still be wrong. A series that was away for more than 30 days counts its whole value again. A series that is away at the start of the range and restarts inside it can read high or low. The latest value is read once a minute, so a command in the last minute before a series goes away can count twice.

The model and the outcome come from the actor patch (see "Reporting a running command"). pr-agent keeps both in its run details and does not report them as metrics. The patch adds the counters `pr_agent_commands_finished_total` (labels `outcome` and `pr_agent_command`, the first word of the request, as pr-agent counts it) and `pr_agent_commands_by_model_total` (labels `model` and `fallback`).

To turn it on, set `dashboard.enabled: true`. It needs `metricsCollector.enabled: true`. The collector admits scrapes only from Prometheus in the namespace `prometheus`, and its ServiceMonitor has the label `release: prometheus`. The stack does not change either. The chart `pr-agent-metrics` makes a ConfigMap with the label `grafana_dashboard: "1"`, and the Grafana sidecar loads it.

## Suspend idle actors

Agent Substrate does not suspend an idle actor by itself. The chart `substrate-idle-suspend` runs a CronJob that does it. Set `idleSuspend.enabled` on an instance, and the stack deploys it for the actors of that instance. The CronJob uses the registration image (`images.registration`). You can delete the chart when upstream ships its own idle policy.

A pr-agent instance reads Prometheus, so it needs `idleSuspend.prometheusUrl`. An opencode instance asks its session gate, so it takes no address.

Warnings:

- An actor that answers at once and keeps working in the background can look idle. Set `idleMinutes` longer than its longest background task.
- A resume, a request or a command that is younger than one scrape interval is not in the data yet, so every signal reads idle just after a resume. The run therefore leaves an actor whose record changed less than `resumeGraceMinutes` ago. Keep it above the scrape interval.
- Upstream documents no drain of a running request on suspend. A suspend at that moment can cut the request.

The chart needs a Prometheus that scrapes `atenet-router`, `atenet-egress`, `ate-api-server` and `atelet`. With the Prometheus Operator, the PodMonitors come from the `substrate-workers` chart (see PodMonitors). The PodMonitors are in the control plane namespace, so the `podMonitorNamespaceSelector` of the Prometheus must include it. Upstream makes a scrape object only on GKE.

### How long to wait

A pr-agent actor with metrics reports the commands it runs (see "Reporting a running command"). With `idleSuspend.busySignal: true`, the chart reads that as the signal `busy`. The actor sends metrics only with `metricsCollector.enabled: true` or with `metricsEndpoint` set, so set one of them. Without metrics, the signal never reads busy. `prometheusUrl` must reach the Prometheus that holds these metrics. While a command runs, the actor is then never suspended, so `idleMinutes` does not have to outlast a review. It only has to outlast what follows the last command: the router events that the comments of the agent cause, which arrive within seconds. `idleMinutes: 2` is enough.

Measured with one agent and a local 30 billion parameter model:

| Merge request | Time the actor was busy | Suspended after the last command |
|---|---|---|
| Small (one file) | about 1 minute | about 12 minutes with `idleMinutes: 10` and no `busy` signal |
| Large, cut into chunks (4 files, 330,000 characters), first run | 12.4 minutes | not measured |
| The same, second run, `idleMinutes: 2` | 15.8 minutes, not suspended in the middle | about 3 to 4 minutes |

The suspend takes about 3 minutes, not 2, because the router counts the last comment events of the agent for a short time after the last command. Your model and merge requests will differ. The busy time is the time that the actor stays awake, so measure it with the gauge `pr_agent_commands_in_flight` before you lower `idleMinutes`.

On an instance you set `idleSuspend.idleMinutes` (default 10), `schedule` (default every minute), `prometheusUrl` and `busySignal`. The stack gives the CronJob the `editor` role in the atespace of the instance. It does not set the other values of the chart, such as a bearer token, a private CA or other queries.

The sections below describe the chart `substrate-idle-suspend` when you install it by hand. Alone, it suspends after 30 minutes and runs every 5 minutes. Set `prometheus.url` for your cluster. If Prometheus needs a bearer token, set `prometheus.bearerTokenSecret.name`. If it uses a private CA, set `prometheus.caSecret.name`.

### Busy probe

An OpenCode tab keeps the router busy, so the Prometheus signals never read idle. Set `busyProbe.enabled` and `busyProbe.url` to the session gate instead. The probe replaces the Prometheus signals. Each run asks a running actor for the time of its last activity, and then whether a turn runs now. The actor is suspended when it runs no turn and its last activity, or its last resume, is more than `idleMinutes` ago. Add the CronJob pods to the `allowFrom` of the gate. If OpenCode has a server password, set `busyProbe.basicAuthSecret.name`, or `busyProbe.password` for a fixed password that is not a secret. A turn that starts in the moment between the last probe and the suspend can still be cut.

| Value | Default | Meaning |
|---|---|---|
| `actors` | `[]` | The `atespace` and `name` of each actor to watch. An empty list renders nothing. |
| `tasks.atespace`, `tasks.maxActiveMinutes` | none | In place of `actors`: see [Actors of tasks](#actors-of-tasks). |
| `schedule` | `"*/5 * * * *"` | Cron schedule of the CronJob |
| `idleMinutes` | `30` | Minutes with no activity before a suspend |
| `resumeGraceMinutes` | `2` | Minutes after the last change of the actor, such as a resume, in which it is never suspended. `0` turns this off. |
| `idleCpuCores` | `0.05` | CPU cores that still count as idle |
| `suspendMode` | `async` | `async` (the upstream default) or `sync`: how the snapshot becomes durable |
| `prometheus.url` | `http://prometheus-operated.monitoring.svc:9090` | Base URL of Prometheus |
| `prometheus.timeoutSeconds` | `20` | Time limit of one query |
| `queries.*` | see `values.yaml` | The PromQL of each signal |
| `image.digest` | all zeros | Digest of the registration image |
| `activeDeadlineSeconds` | `300` | Time limit of one run |
| `startingDeadlineSeconds` | `120` | A run that starts later than this is skipped. |
| `suspend` | `false` | Set to `true` to stop the schedule and keep the chart. |

### Actors of tasks

Set `tasks` in place of `actors` for an atespace whose actors come and go with task records (`AgentTask`). The run lists the actors itself. It needs the busy probe. The release namespace needs the label `ate.dev/api-access=true`, because the run connects to ate-api-server directly. For each running actor:

1. It reads the record of the task in the release namespace. The first part of the actor name is the name of the record.
2. If there is no valid record, it suspends the actor at once, busy or not. A record is valid when it is not expired and not in deletion, and when it names the UID and the base commit of the actor.
3. If the actor is running for `tasks.maxActiveMinutes` since its last resume, it suspends the actor at once, busy or not.
4. Any other actor gets the busy probe, as above.

Before a suspend at once, the run reads the actor again. If it is gone, stopped or replaced under the same name, the run leaves it alone.

If the run cannot read the actors or the records, it suspends nothing and fails. A read error is not a missing record. One failing actor does not stop the check of the others. The limits work without GitLab, because the run is in the cluster. They are checked once for each `schedule`, so an actor can run for up to one period longer.

### When an actor is suspended

A run suspends an actor only when all of these are true:

- `kubectl ate` reads the actor, and the state is `ACTOR_STATE_RUNNING`.
- The actor's `metadata.updateTime` is at least `resumeGraceMinutes` old. Every update of the actor sets it, a resume included. A missing or invalid time fails the run. With `resumeGraceMinutes: 0` the run does not read the time.
- Every `health` query returns a number above 0. This proves that each metric source is scraped.
- Every signal query returns exactly one number, and each says idle.

| Signal | Busy when |
|---|---|
| `routed` | The router counted a request for the template of the actor in the idle time. |
| `resumed` | The API server resumed the actor in the idle time. |
| `inflight` | Any request or tunnel through the router was open in the idle time. This signal covers every actor. |
| `egress` | The egress proxy had a request to an outside host in flight in the idle time (counted inside its tunnels, one for each call; an idle open connection does not count). An actor that waits for a model answer is quiet on every other signal, and a suspend closes its outbound connections. This signal covers every actor. A call shorter than a scrape can be missed, and plain TCP passthrough is not counted. |
| `busy` | Optional, off by default (`busy.enabled`). An agent that reports commands in flight exports a gauge (`busy.metric`, default `pr_agent_commands_in_flight`) that is 1 while a command runs. Its label (`busy.actorLabel`, default `ate_actor`) holds `<atespace>/<actor>`. The signal is busy when the gauge was above 0 at any time in the idle time. A missing series counts as 0. |
| `cpu` | The CPU rate over the idle time is above `idleCpuCores` (default 0.05). |

A crash or a suspend in the middle of a command can leave the `busy` gauge at 1. If the gauge was above 0 for the whole of the last `busy.maxMinutes` (default 30), the run ignores the `busy` signal and logs one line that names the cap. Set the cap above the longest command. The other signals still apply.

Any other result suspends nothing and fails the run. One failing actor does not stop the run for the other actors. The queries are values in `queries.*`. If your Prometheus names the metrics or labels in another way, change the queries.

Each actor of `substrate-actor` has its own template, so a template signal is an actor signal. If actors share a template, a busy actor keeps the others awake.

## PodMonitors

When an instance turns on idle suspend, the chart `substrate-stack` turns on `observability` of the `substrate-workers` chart of Agent Substrate. That chart makes the PodMonitors of the control plane, once for all instances, and each series carries the label `app` of its pod. Set the label that Prometheus selects them by in `runtime.monitoring.podMonitorLabels`.

## Tests

Run the checks in the kube-devenv image:

```
make test-commit
```

- `make charts` finds every `Chart.yaml` under `charts/`, lints each chart and validates what it renders, with the test values in `tests/values/<directory of the chart>/`. A new chart needs no entry in the Makefile.
- `make test-charts` runs the helm-unittest tests of every chart that has a `tests/*_test.yaml`, among them those of `substrate-idle-suspend`.
- `make test-scripts` runs the unit tests of the patch (`tests/test_actor_patch.py`) and of the scripted mock (`tests/test_scripted_mock.py`), the idle suspend script against stubs of `kubectl-ate` and `curl` (`charts/services/idle-suspend/tests/idle_suspend_test.sh` and `task_suspend_test.sh`, which need bash and jq) and `tests/render.sh`. It renders the parent, the stack and each agent for the two GitLab examples and for the stacks in `tests/values/ai-agents/` (each type alone, and all types), and it checks the failures, the ownership of each agent and that every chart is reached by an Application. `tests/test_examples.py` renders every file in `examples/` through every chart of this repository below the parent. `tests/test_keyed_schema.py`, `tests/test_contract.py` and `tests/test_storage.py` check the values schema, the contract cases in `tests/contract/` and the storage profiles. `tests/test_task_image.py` checks that both OpenCode images have the same OpenCode version.

`make test-shim` needs Docker. It runs the webhook shim with the config of the chart against a router that is slow or fails. `make test-images` includes it.

`make test-access-proxy` needs Docker too, and `make test-images` includes it. It runs the access proxy and the model gateway with the config of the charts. An actor clones a repo from a real Git server, and requests that must fail are sent to the proxy. The servers record what arrives. It does not test the token of a real Agent Substrate or the NetworkPolicy.

The charts are not applied to a cluster by these checks. To test an agent on a cluster without a model server, use the mock model: see [Test an agent without a model](#test-an-agent-without-a-model).

## Images

Each directory of `images/` is one image, and `images/task-agent` is one image for each stack. CI builds each image on x86_64 and on arm64 and runs its smoke test. On `main`, it pushes the images to `ghcr.io/bbaliyan/kube-ai-agents/<name>:main-<short sha>` and writes their digests to the summary of the run. Pin an image by its digest.

| Image | What it is |
|---|---|
| `opencode-agent` | The workspace of an OpenCode session: OpenCode, `git`, `rg`, `jq`, `pdftotext`, `glab` and `kubectl`. It runs as user 10001 and serves the OpenCode web UI and API on port 4096, or on `OPENCODE_PORT`. |
| `task-agent` | The workspace of a task: OpenCode, `git`, `rg`, `jq` and Python with `pip` and `uv`. It has glibc. It runs as user 10001, clones the repo of the task and serves the OpenCode API on port 4096, or on `OPENCODE_PORT`. |
| `task-agent-dotnet`, `task-agent-node`, `task-agent-java` | The same workspace with another stack: the .NET SDK 10, Node 26 with `npm`, or the JDK 25 with Maven. Each is a stage of `images/task-agent`. They also have PostgreSQL 17, Chromium with its driver and `python3`. See [Package archives](#package-archives) and [Database and browser](#database-and-browser). |
| `mock-mcp` | The MCP reference server `server-everything`, for tests. It serves Streamable HTTP on port 3001, at the path `/mcp`. |
| `session-gate` | The session gate (see [Session gate](#session-gate)). It serves HTTP on port 8080. With the argument `task` it is the [task gate](#task-gate), and it holds the UI files of the same OpenCode release as `opencode-agent`. The build runs its unit tests, and it fails if it finds no UI files. |

The config allows only the model gateway as a provider. The public models that OpenCode ships with are off, and a project config cannot turn them on. A project config can change a setting such as the gateway URL, so the egress policy of the actor limits where it connects.

The entrypoint of `opencode-agent` writes the OpenCode config from these variables, then starts the server:

| Variable | What it sets |
|---|---|
| `OPENCODE_GATEWAY_URL` | Required. The base URL of the OpenAI-compatible model gateway, with `/v1`. |
| `OPENCODE_MODEL` | Required. The model name that the gateway serves. The model of OpenCode is `gateway/<name>`. |
| `OPENCODE_MODELS` | Optional. A JSON list of more model names that the gateway serves. The user can pick them in the UI. |
| `OPENCODE_MCP_SERVERS` | Optional. A JSON list of remote MCP servers: `[{"name": "...", "url": "...", "headers": {...}}]`. |
| `OPENCODE_SERVER_PASSWORD` | Required. The password of the server. The user name is `opencode`. |
| `OPENCODE_GATEWAY_API_KEY` | Optional. The key of the gateway, if no egress proxy adds it. |
| `OPENCODE_PORT` | Optional. The port of the server. The default is 4096. The router of Agent Substrate sends to port 80 of an actor, so an actor sets 80. |

The entrypoint of `task-agent` reads the name of the actor, `<task id>-<base commit>`. It clones the repo, makes the local branch `task` at the base commit, writes the OpenCode config and starts the server. A name of another form stops it. It reads these variables, and `OPENCODE_GATEWAY_URL`, `OPENCODE_MODEL`, `OPENCODE_SERVER_PASSWORD` and `OPENCODE_PORT` from the table above:

| Variable | What it sets |
|---|---|
| `TASK_REPOSITORY_URL` | Required. The http URL of the repo. |
| `TASK_NAME_FILE` | Optional. The file with the name of the actor. The default is `/run/ate/actor/name`. |
| `TASK_PACKAGE_URLS` | Optional. For Python, the URLs of the Python repositories of a registry, with a space between them. The first one is the default index. The image adds `simple/`. For another stack, the one URL of the directory of the package archives. |
| `OPENCODE_CONTEXT_LENGTH`, `OPENCODE_OUTPUT_LENGTH` | Required. The limits of the model, in tokens. |

- **Logins:** the image holds no credential. Git, OpenCode, `pip` and `uv` send a placeholder with each request, the first one included. The egress gateway of the actor replaces it.
- **Approvals:** no session waits for a person to approve a tool. The config of a repo cannot change this, and it cannot name another model.
- **Bundle:** a Git hook writes the files of the branch `task` to the Git bundle `/workspace/repo/.task/bundle`, as one commit on top of the base commit. The commits of the agent are not in it. A branch that changes no file has no bundle. When the hook fails, there is no bundle, and the next commit makes it again. The same is true after some renames of the branch. If `.task` is not writable, the old bundle stays until the container starts again. The agent can break the hook, so a reader of the bundle must trust nothing in it. A tool that sets `core.hooksPath` turns the hook off.
- **Clone:** the actor stops when the clone does not end in 90 seconds.
- **Python packages:** a `uv.lock` holds the URLs of its registry. A lock file that names another host does not install.
- **Limits of a stack:** there is no C compiler in the images. The Python image has no browser and no database. The .NET image has only the runtime of its SDK.
- **Another stack:** add a stage on `services` with its own `stack.sh` and `TASK_STACK`, before the stage of Python. Add its files to `task-deps`, its name to `STACKS` in the Makefile, and a sample project to `tests/task-stacks`.

### Package archives

The stacks `dotnet`, `node` and `java` use no package registry. One archive holds every package that the lock files name, and the build tools read it offline from `/opt/deps`. The name of an archive is a hash of the lock files, so each commit gets its own packages.

| Stack | Lock files | Manifests | Directory in the archive |
|---|---|---|---|
| `dotnet` | each `packages.lock.json` | each `*.csproj`, `*.fsproj` and `*.vbproj`, `Directory.Build.props` and `Directory.Packages.props` | `nuget/`, the `.nupkg` files |
| `node` | each `package-lock.json` | each `package.json` | `npm/_cacache/content-v2/`, the content store of npm |
| `java` | `.mvn/checksums/checksums.sha256` | each `pom.xml` | `m2/`, the layout of a Maven repository |

- **Name of a set of files:** run `sha256sum` on the files, with paths from the root of the repo, in the order of the paths in the C locale. The name is the SHA-256 of that output. The files are the ones that Git tracks. A link, or a path with a backslash or a line break, has no name. `tests/task-stacks/archive-names.json` is a fixed example.
- **`task-deps use`** gets `<name of the lock files>.tar` and unpacks it to `/opt/deps`. It does nothing if these packages are there already. The entrypoint runs it. If it fails or takes more than 20 seconds, the actor starts without the packages of the commit, and its log says so.
- **`task-deps pull`** gets `requests/<name of the manifests>-<name of the lock files of the base commit>.tar` and the archive for the lock files in it. Then it adds these lock files to the Git index. The manifests must be committed. The archive of a request holds each lock file of the repo and nothing else. For a base commit without a lock file, the second name is the SHA-256 of an empty input.
- **`TASK_DEPS_URL`** is the directory of the archives, with a `/` at the end. The entrypoint makes it from `TASK_PACKAGE_URLS`. Another user of the image, such as a build job, sets it.
- **Messages:** `task-deps` prints no `{` and no line break of a path. A CI runner can take a JSON object in a log for a command.

To build with the archive in a job, set `HOME` and `TMPDIR` first. Then read `/usr/local/share/task-agent/stack.sh` and run the command of the stack. `/opt/deps` can be read-only.

| Stack | Command |
|---|---|
| `dotnet` | `dotnet test -m:1 -p:RestoreLockedMode=true -p:RestorePackagesWithLockFile=true -p:RestoreSources=/opt/deps/nuget` |
| `node` | `npm ci`, and then the scripts of the repo |
| `java` | `mvn -B -ntp verify` |

These settings win over the ones of the repo:

- **.NET:** a project can turn the locked mode off, and only an argument wins over a project. `-m:1` is for a job that cannot write to `/tmp`, because MSBuild puts the sockets of its other processes there. If a project has no lock file, the restore makes one and does not fail.
- **npm:** `stack.sh` sets the cache and the offline mode. They win over `.npmrc`.
- **Maven:** `stack.sh` sets the offline mode and the checksums in `MAVEN_ARGS`. They win over `.mvn/maven.config`, so the repo needs only the file with the checksums.

A repo must have this:

- **.NET:** set `RestorePackagesWithLockFile` in the projects. Remove `packageSourceMapping` from `nuget.config`, because the restore then fails with NU1100.
- **Maven:** pin the version of each plugin.

### Database and browser

- **PostgreSQL:** `task-postgres <command>` starts an empty server on loopback, runs the command and stops the server. The command finds it in `PGHOST`, `PGPORT`, `PGUSER` and `DATABASE_URL`. It does not run as root. A signal stops the command and the server. After a KILL the server stays, and the next run says how to stop it. For a second server at the same time, set `PGPORT`.
- **Chromium:** `CHROME_BIN` is its path. Start it headless with `--no-sandbox`, because the sandbox of Chromium needs rights that an actor does not have.
- **SQL Server:** the image does not hold it, and `task-sqlserver` always fails with the reason.
- **Containers:** none can start. `TASK_SANDBOX` is set, so a test can skip itself.
- **User 64000** is there for a build sandbox. An actor runs as user 10001.

To build an image and run its smoke test, run `make test-image-<name>` on a host with Docker. `make test-images` does it for each image.

## What an update keeps for an OpenCode user

A new image, or another change of the values of an actor, moves the actor of each user to a new template. The actor keeps `/home/opencode` and `/workspace`: the sessions with their history, the files, the clones and the changes that are not committed. Everything outside these two directories starts again from the image, and running processes end.

`sources.substrate.revision` must name a revision whose `substrate-actor` chart has `durableDirs`.

An actor that was registered before this chart had the two directories cannot take them over. Agent Substrate refuses to move it, so it keeps working on its old version, and the Application `<name>-registration` fails. Recreate each such actor once:

> **Warning:** deleting an actor deletes its sessions and files. You cannot undo this.

1. Ask the user to push the work that must stay.
2. If the user needs a session later, run `opencode session export <session id>` in the actor, and store the output outside the actor.
3. Suspend the actor with `kubectl ate suspend actor <user> -a <atespace> --mode=sync`.
4. Delete it with `kubectl ate delete actor <user> -a <atespace>`.
5. If a sync of `<name>-registration` is running, run `argocd app terminate-op <name>-registration`.
6. Run `argocd app sync <name>-registration`. Its Job creates the actor again.
7. If you stored a session, run `opencode session import <file>` in the new actor.

## An update that does not finish

If the new image of an agent cannot start, the agent keeps working on its old version. The Application `<name>-registration` fails, and the log of its Job gives the reason.

1. Correct the values and push the commit. The new sync starts when the old one ends, after about 10 minutes.
2. If you do not want to wait, run `argocd app terminate-op <name>-registration`.
3. Verify that the Application is `Synced` and that its last sync succeeded.

Do not delete the Job. Its finalizer keeps it until the sync ends.

An agent that is new has no old version. It works after you correct the values.

## Use kubectl ate

`kubectl ate` acts as the account `ate-client` by default, and that account has no rights here. To act as the operator:

1. Get the right to create a token of the account `substrate-operator` in `ate-system`. That account owns the whole control plane, so give this right to operators only.
2. Run `export ATE_CLIENT_SERVICE_ACCOUNT=substrate-operator`.
3. Run `kubectl ate get atespaces` to verify the access.

### Correct an access policy

The Job of `substrate-atespaces` fails when an account has a role that it must not have. Its log names the atespace, the role and the account. An update replaces the whole policy, and the server accepts it only with the `uid` and the `version` of the live policy. So start from an export:

1. Act as the operator (see [Use kubectl ate](#use-kubectl-ate)).
2. Export the policy: `kubectl ate get access-policy -a <atespace> -o yaml >policy.yaml`.
3. Remove the members that must go from `bindings` in the file. If a binding has no member left, remove the whole binding. Keep `metadata` as it is.
4. Apply the file: `kubectl ate update access-policy -a <atespace> -f policy.yaml`.
5. If the answer is `Aborted`, the policy changed after the export. Start again at step 2.
6. Sync `substrate-atespaces` again.

For the global access policy, use `--global` in place of `-a <atespace>`.

## Move an existing stack to one owner

Before this version, the registration account of each agent and `ate-client` owned the whole control plane.

1. Add the label `ate.dev/api-access: "true"` to the namespace of each instance. See [The way to the control plane](#the-way-to-the-control-plane).
2. In one commit, set all three revisions:
   - `targetRevision` of the Application that renders `charts/stack/ai-agents`, to this version.
   - `sources.agents.revision`, to the same version.
   - `sources.substrate.revision`, to a revision whose registration chart has the value `operator`.
3. Let Argo CD sync.
4. Verify that the Application `substrate-atespaces` is healthy.
5. If its Job fails and names accounts, remove them ([Correct an access policy](#correct-an-access-policy)).
6. Read the policy of each atespace with `kubectl ate get access-policy -a <atespace> -o yaml`. Verify that you know each account in the namespace of the instance.

Steps 4 to 6 matter because an old account owned everything. It could have given a role to anyone, and such a grant outlives the move.

If only the parent is old, the Application `substrate` does not render and nothing changes. The error names the revisions. If only `sources.substrate.revision` is old, the Applications `substrate-atespaces` and `<name>-registration` fail, and the accounts have no rights until you correct it.

The old accounts lose their rights when `ate-api-server` restarts with the new list. The Job of the operator then sets the owner of each atespace. The actors and their state stay. Argo CD also removes the old Roles in `ate-system`, which let the accounts of an agent forward a port to any Pod there. Verify it with `kubectl get roles -n ate-system`: no Role `<name>-registration-*` or `<name>-idle-suspend-*` is left.

## Change the namespace of an instance

Change `agents.<key>.namespace`, and make the new namespace with its labels and Secrets first. The operator makes the account in the new namespace the only owner of the atespace. The old account loses its role, and so does each account that it gave a role. The registration in the new namespace then gives the roles again.

## Remove an instance

> **Warning:** with `registration.unregister: true`, this deletes the actors and their state. You cannot undo this. It is always so for the type `task`, where it deletes every open task. Publish or close the open tasks first.

1. If the actors must go too, set `registration.unregister: true`, and let Argo CD sync.
2. Delete the entry from the file that defines it. An empty map or `null` in a later file removes nothing.
3. Let Argo CD sync, and wait until the Application `<name>` is gone.
4. Verify that `substrate-atespaces` is healthy. Its Job deletes the atespace if it is empty.
5. Delete the Role and the RoleBinding of the deployment account, which stay: `kubectl delete role,rolebinding <name>-deployer -n <namespace>`. Nothing uses them now, but a new instance with the same key would get their rights.
6. If the type is `task`, the rights of the pipeline accounts stay too. Delete them: `kubectl delete role,rolebinding <name>-task-start <name>-task-publish <name>-task-clean-up -n <namespace>`.
7. If the type is `task`, delete its records, which stay too: `kubectl delete agenttasks --all -n <namespace>`.

Argo CD changes the list of the operator only when the Applications of the instance are gone. So the account keeps its role until the hook ends.

Argo CD deletes the Applications of the instance before its project. It does not delete the namespace or your Secrets.

By default, the actors, their templates and the atespace stay registered in Agent Substrate. With `registration.unregister: true`, a hook deletes everything in the atespace first, also the actors that a client created at run time. The hook keeps the empty atespace and its access policy, so it can run again after a failure. The operator deletes the empty atespace.

Keep `false` for pr-agent and opencode if you want to keep the state: `true` deletes the saved sessions of each user. A type whose clients create actors at run time needs `true`, because nothing else removes those actors.

With `false`, the atespace stays as it was, also its owner: the account `<name>-registration` of the removed instance. That account no longer exists, but a new account with the same name and namespace gets its role. The Job of the operator names each such atespace in its log, with its bindings. Before you give the namespace to another instance:

1. Delete the actors, the templates and the tags of the atespace as the operator, with `kubectl ate delete`.
2. Sync `substrate-atespaces`. Its Job deletes the empty atespace. It fails if an account in the namespace of another instance has a role in an atespace that stays.

### If the hook of a removal fails

The sync of the whole stack waits for the hook. Argo CD deletes a failed hook Job and makes it again by itself, until the hook succeeds. The hook only deletes, and it accepts what is gone already, so each try is safe.

1. Read the log of the hook: `kubectl logs -n <namespace> -l app.kubernetes.io/instance=<name>-registration --tail=-1`. The log goes with the Job. If there is none, wait for the next try.
2. Correct the cause. For example, stop a client that still creates actors.

If there is no Job at all, look at the conditions of the Application `<name>-registration`. If it does not render, for example because its revision is gone, Argo CD cannot load the hook. After about 3 minutes without a render, Argo CD also removes the finalizers of the hook, and the parent puts them back. Correct the values or the revision before you remove the instance. If you cannot, delete the actors, templates and tags as the operator with `kubectl ate delete`, and remove the finalizers as below.

If the log says `PermissionDenied`, the account has no role in the atespace. Verify it as the operator with `kubectl ate get atespace <key>`:

- If the answer is `NotFound`, nothing is left in Agent Substrate. The operator deleted the empty atespace before the hook could report. Remove the finalizer as below.
- If the atespace exists, delete its actors, templates and tags with `kubectl ate delete`. Then remove the finalizer as below.

> **Warning:** without its finalizer, the Application goes at once and the hook does not run again. Argo CD then leaves its objects behind.

1. Remove the finalizers: `kubectl patch application <name>-registration -n argocd --type merge -p '{"metadata":{"finalizers":null}}'`.
2. Delete what stays in the namespace of the instance: the Jobs, the ConfigMap and the service account. Run `kubectl delete jobs,configmaps,serviceaccounts --wait=false -n <namespace> -l app.kubernetes.io/instance=<name>-registration`.
3. If a Job does not go, remove its finalizer: `kubectl patch job <job> -n <namespace> --type merge -p '{"metadata":{"finalizers":null}}'`.
4. Sync `substrate-atespaces`. Its Job deletes the empty atespace.

The other Applications of the instance keep their finalizers, so Argo CD deletes their objects.

### Use the key again

Use a new key for a new instance. Agent Substrate checks the rights of a call before it writes, and it knows an atespace only by its name. So a call of the old instance that is still running can land on the new atespace ([known limitations](https://github.com/agent-substrate/substrate/blob/v1.1.0/docs/guides/authorization.md#known-limitations)).

If you must use the same key:

1. Verify that every Pod of the old instance is gone.
2. Verify as the operator that `kubectl ate get atespace <key>` answers NotFound.
3. Wait 5 minutes, so that no call is still running.
4. Add the instance again.

## Remove an OpenCode user

Removing a user from `opencode.users` removes the route and the actor definition. It does not delete the registered actor, its state, its Secrets or its tokens.

> **Warning:** deleting an actor deletes its state. You cannot undo this.

1. Ask the user to push the work that must stay.
2. Delete the user from `opencode.users`, and let Argo CD sync.
3. Delete the actor `<instance>/<user>` with `kubectl ate delete actor`.
4. Delete the Secrets of the user.
5. Revoke the tokens of the user at the service that issued them.

## Remove the stack

Every Application and project of the stack has the resources finalizer. When you delete the root Application with cascade, Argo CD deletes the Applications and what they made. Do not put your root Application in the project `ai-agents-stack`: the root and the project would wait for each other.

The cascade stops the running actors, because it deletes the worker pool. It does not delete the control plane. The namespace `ate-system` is marked `Prune=false,Delete=false`, and the install Job creates the control plane outside Argo CD.

To remove the control plane too, do these steps.

> **Warning:** these steps delete the database of the control plane. You cannot undo this.

1. Delete every entry of `agents`, and let Argo CD sync.
2. Delete the root Application with `argocd app delete <root> --cascade` or in the Argo CD UI. If the root has no finalizer, `kubectl delete` leaves its Applications behind.
3. Wait until the Applications of the stack are gone.
4. Delete the namespace with `kubectl delete namespace ate-system`.
5. Delete the namespace `podcertificate-controller-system`.
6. List the cluster-scoped objects with `kubectl get crd,clusterrole,clusterrolebinding,clustertrustbundle -o name`.
7. Delete the CustomResourceDefinitions whose name ends in `.ate.dev`. If the stack made the stub `podmonitorings.monitoring.googleapis.com`, delete it too.
8. Delete the ClusterRoles and bindings `ate-api-server`, `ate-controller`, `atelet` and `podcert-ate-dev-signer`.
9. Delete the ClusterTrustBundles whose name contains `ate.dev`.

## Limits

- The project `ai-agents-stack` allows a ClusterRoleBinding, because the install binds a cluster role. Any source that the project allows can therefore escalate. Allow only repositories that you trust.
