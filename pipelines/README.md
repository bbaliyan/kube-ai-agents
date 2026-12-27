# Task pipelines

These are the GitLab pipelines of the agent type `task`. Everything that comes from an actor is hostile. The code of each step is in the image `images/task-tools`, so a job checks nothing out.

| Pipeline | How it starts | What it does |
|---|---|---|
| start | A person, with the number of a ticket | Makes an actor, its egress policy and the task record. Puts the link on the ticket. |
| publish | The same person, with the ID of the task | Turns the work of the actor into a draft merge request. |
| packages | A person, with the ID of a task or for the default branch | Lists the packages that the agent wrote. After an approval, it makes the lock files and the archive of the packages. |
| clean-up | A schedule | Closes tasks that are done, expired or not used. Deletes the record, the actor and its snapshots. |

The files:

- `task.gitlab-ci.yml` holds the jobs. You include it.
- `example.gitlab-ci.yml` is an example of the CI file of one instance.
- `clean-up-alert.yaml` is an example of the alert for a clean-up that stopped.

## Set up the control project

The OpenTofu module [gitlab-task-agents](../tofu/gitlab-task-agents/README.md) makes everything of this section and the runners in GitLab. Do these steps by hand only when you do not use it.

The control project is the place where people run the pipelines. Make one for each instance. **Nothing in it is trusted**, because a developer needs the right to merge there to run a pipeline on a protected branch.

GitLab 17.11 or later is necessary, on any tier. These are the features and the first release of each:

| Feature | GitLab |
|---|---|
| Inputs of a pipeline that a person starts | 17.11 |
| `ci_pipeline_variables_minimum_override_role: no_one_allowed` | 17.1 |
| `artifacts:access: none` | 16.11 |
| `regex` of an input | 16.5 |
| `id_tokens`, with the claims `user_id`, `user_login`, `project_id` and `ref_protected` | 15.7 |

1. Make a second project for the CI file, which only the platform owners can change. Copy `example.gitlab-ci.yml` there and set the inputs.
2. Make the control project. Give the developers the role Developer. Give no developer the role Maintainer, because a Maintainer can set CI/CD variables.
3. Set the CI/CD configuration file of the control project to the file of the second project.
4. Protect the branch `main`. Allow developers to merge, and allow no one to push.
5. Set the minimum role for pipeline variables to `no_one_allowed`. Pipeline variables replace the variables of GitLab, so this is necessary.
6. Set the visibility of CI/CD to "Only Project Members". Turn on the job token allowlist and leave it empty. Keep "Allow Git push requests to the repository" off. `access: none` does not stop a job token.
7. Turn off "Keep artifacts from most recent successful jobs" (Settings > CI/CD > Artifacts). If it is on, GitLab keeps the bundle of an actor and ignores the expiry of one hour.
8. In the repo, open a **confidential** issue for the audit record, with a platform owner as its author. Set its number in `audit-issue`. See [Audit record](#audit-record).
9. In the repo, add the opt-in file `.gitlab/task-agents.yml` to the default branch. The start reads only if it exists.
10. Add a schedule for `main`, for example each hour. See [Clean-up](#clean-up).

## Runners

Use one runner for each step, with its own tag. Make each one protected, locked to the control project and not privileged.

**Only a merge request that the bot user opened counts, for the publish and for the clean-up.** A person can open and close a merge request for the same branch, and that has no effect. So `task-push` and `task-clean-up` must use tokens of the same user. If they do not, a merged or closed request does not close its task. Keep this user when you replace a token. A project access token makes a new user each time. Use a service account or rotate the token.

| Runner tag | Kubernetes account | GitLab token | Network |
|---|---|---|---|
| `task-start` | start | Yes: `api`, role Reporter | GitLab, the Kubernetes API |
| `task-base` | publish | Yes: `read_repository`, role Reporter | GitLab, the Kubernetes API |
| `task-fetch` | none | No | GitLab, port 8081 of the gate |
| `task-rebuild` | none | No | GitLab |
| `task-push` | publish | Yes: `api`, `write_repository`, role Developer | GitLab, the Kubernetes API |
| `task-clean-up` | clean-up | Yes: `api`, a token of the same bot user as `task-push` | GitLab, the Kubernetes API |
| `task-resolve` | none | No | GitLab, the registry |
| `task-fill` | none | No | GitLab, the registry, the store |

`task-resolve` and `task-fill` are for [packages](#packages) only. The job `list` runs on `task-rebuild`, and the job `approve` on `task-start`.

- Mount the GitLab token as the file `/var/run/task/gitlab/token`. Use the token of a bot. Do not use a CI/CD variable: every job of the project gets it.
- `task-start` and `task-clean-up` need a token for Agent Substrate, with the audience `api.ate-system.svc`, as the file `/var/run/ate/token`. Use a projected service account token. See [The way to Agent Substrate](#the-way-to-agent-substrate).
- When `task.handoff` is set in the instance, `task-start` also needs a read-only token for the policy repo. Mount it as the file `/var/run/task/policy/token`. Use a token with `read_api` and `read_repository` and the role Reporter on the policy repo. The IDs in `task.handoff` are set at deployment and do not come from the pipeline. See [task.handoff](../docs/agent-values.md#task-only).
- Mount the upload token of the store as the file `/var/run/task/store/token`, for `task-fill` only.
- `task-resolve` starts as root with the capabilities that your sandbox needs, and has no secret and no service account token.
- Limit the CPU, the memory and the ephemeral storage of every pod.
- If GitLab has a private CA, mount it and set `ca-file`.

### The address of GitLab

`gitlab-url` is the address that the jobs use. `gitlab-issuer` is the external address of GitLab, which GitLab writes into the ID tokens as the issuer. Set it when the two are not the same. The keys for the ID tokens come from `gitlab-url`.

**Use https.** `http://` is possible only for a Service of the cluster (a name that ends with `.svc` or `.svc.cluster.local`), when the jobs cannot reach the external address. Then you must set `gitlab-issuer`.

> **Warning:** with http, the GitLab token of a step crosses the network of the cluster in clear text, as the token of the runner does in such a setup. The keys for the ID tokens also arrive with no protection. A person who can change this traffic can act as another person.

### The way to Agent Substrate

`task-start` and `task-clean-up` call the Service `api` in `ate-system`, the only namespace that Agent Substrate installs in. The token must have the audience `api.ate-system.svc`. A NetworkPolicy of Agent Substrate admits only pods in a namespace with the label `ate.dev/api-access=true`.

1. Put the runner pods of `task-start` and of `task-clean-up` in namespaces with this label. Give the label to no other runner namespace.
2. Give the accounts these rights and no others:

| Account | Kubernetes, in the namespace of the instance | Role in the atespace |
|---|---|---|
| start | `create`, `list` on `agenttasks`; `get` on the ConfigMap `<instance>-task` | `editor` |
| publish | `get` on `agenttasks` | none |
| clean-up | `list`, `delete` on `agenttasks`; `get`, `patch` on the Lease `<instance>-task-clean-up` | `editor` |

`kubectl-ate` also lists ClusterTrustBundles, to verify the server. Default Kubernetes RBAC allows this for every service account.

> **Warning:** never give an account of a pipeline `pods/portforward`, or `list` on pods, in `ate-system`. A forward to a pod of `atenet-egress` reaches listeners that trust each caller, and they give out the credentials of every actor.

### The network of fetch and rebuild

Every pod needs GitLab, because the runner moves the artifacts in the pod of the job. So a NetworkPolicy cannot block the Git address for *fetch* and *rebuild*, and both hold the job token. All of these must be true:

- A NetworkPolicy allows *rebuild* to reach GitLab and DNS, and *fetch* also port 8081 of the gate. It allows no Kubernetes API, no API of Agent Substrate and no other address.
- The pods have no service account token (`automountServiceAccountToken: false`).
- The job token allowlist of the control project is on and empty. In the repo, the control project is not on the allowlist.
- Pushing to a repository with the job token is off, in the repo and in the control project.
- *rebuild* runs with its two kernel filters. It refuses to run without them. See [Isolation](#isolation).

## Start

`task-tools start` does this:

1. It verifies the ID token of the job: the signature, the issuer, the audience, the expiry, the project and the protected branch.
2. It checks in GitLab that the person is an active member of the repo with the role Developer or higher.
3. It reads the head of the default branch, the opt-in file and the ticket. The ticket must be open. The audit issue must be confidential.
4. It counts the task records of the person. The limit is 5.
5. It makes the actor, then its egress policy, then the notes, then the record.

The record comes last because it opens the task. The gate wakes no actor that has no record. When a step fails, the program removes the actor and the notes.

### The user of the web login

The gate compares the user of the web login with `webUser` of the record. `web-user-claim` names the claim that `start` writes there. It must be the value that your login sends.

| Claim | Risk |
|---|---|
| `user_id` (default) | None of this kind: GitLab never gives an ID to a second person. |
| `user_login` | A person can change their login. Then another person can take it, and can open the tasks of the first one. |
| `user_email` | An address can go to another person, for example after someone leaves. The new owner can open the tasks. |

With `user_login` or `user_email`, close the tasks of a person when their login or address changes. The publisher always compares the user ID.

## Publish

Four jobs run one after the other: *base*, *fetch*, *rebuild* and *push*.

- *base*, *fetch* and *push* each verify the ID token of their own job and compare it with the record. So another person cannot retry a job of the pipeline.
- *base* reads the record and gets the base commit from GitLab.
- *fetch* gets the bundle from the gate, with a limit on size and time. It follows no redirect.
- *rebuild* makes one clean commit. It is described below.
- *push* reads the record again and gets the base from GitLab again. It takes only the new objects from *rebuild*, and checks the commit and every change again. It also builds the expected tree itself, and the commit must have exactly this tree. Then it pushes `agent/<task>` and opens a draft merge request.

A new publish replaces the commit on the branch. Every open merge request of the branch becomes a draft before the push and again after it, also one that a person opened. This is not a lock. Let only Maintainers merge into `main` of the repo of the agents, keep the bot a Developer, and look at the last commit before the merge.

*push* refuses in these cases:

- Its merge request is merged or closed, or the task is closed.
- A person pushed to the branch, amended the commit or rebased it.
- The branch exists, but *push* opened no merge request for it. Then someone else made the branch. Look at it and delete it.
- Another person opened a merge request for the branch before the first publish. The message names it. Close it.

It checks the task and the merge request immediately before the push and again after it. If one of them ended in between, *push* puts the previous commit back. Each push names the commit that it replaces, so GitLab refuses it when the branch moved.

One limit: a person who writes the name and the address of the agent into a commit on the base looks like the agent. The next publish replaces this commit.

The pipelines need the right to force a push to `agent/*`. GitLab allows it for a Developer when the branch is not protected.

## Packages

An agent cannot add a package alone, because no package manager can run on a file of a branch outside a sandbox. The action `packages` lists what the agent wrote, and a person approves the list. This works for the stacks `node`, `dotnet` and `java`.

> **Warning:** the code of an approved package runs in the actor and in the sandbox of the build. The plugins of Maven also run in *resolve*. Read each name before you approve it.

### Approve the packages of a task

1. Start the pipeline with the action `packages` and the ID of the task. Leave `approve` empty.
2. Open the job `list` and read both tables: what differs from the base commit, and the whole list. No name was looked up so far.
3. Copy the digest that the job prints.
4. To approve, start the same pipeline again with this digest in `approve`.
5. When the job `fill` passes, tell the agent to run `task-deps pull` and to commit the lock files.

As with a publish, only the person who started the task can do this. That person must also be in `developers`.

The new names of indirect packages are in the merge request, because the registry gives them after the approval.

### Prepare a new repo

1. Start the pipeline with the action `packages` and no task. It then works on the head of the default branch.
2. Approve the digest as above.
3. Download the artifact `fill/lock-files.tar` of the job `fill` within 1 day.
4. Unpack it in the root of the repo and commit the lock files.
5. Add the manifests and the lock files to `allowed-paths`. For Maven, the lock file is `.mvn/checksums/checksums.sha256`.
6. If a lock file is larger than 1 MiB, set `max-blob-bytes` above its size.

### What each job does

| Job | What it does | What it refuses |
|---|---|---|
| `list` | Rebuilds the commit as in a publish, reads the manifests as data and writes the request | Anything that it cannot show as a plain value. A digest in `approve` that is not the one of its request |
| `approve` | Verifies the ID token of the job and writes the request to the audit issue | A person who is not in `developers` |
| `resolve` | Runs the package manager on the approved list and on the lock files of the base commit | A request or an approval with another digest. Lock files that are not the ones of the request |
| `fill` | Verifies the lock files, gets each file from the registry and uploads the archive, then the lock files | The same. A package from another address, a file with another hash, and too many or too large files |

The request is one file, `list/request.json`, and its digest is the SHA-256 of this file. `approve` is an input, so nobody can change it after the start. Each job computes the digest again. So a retry of an earlier job cannot slip in another request.

If the name of a request is taken in the store, an approved run made these lock files from the same input. Then *fill* works with the stored ones.

`contentHash` of NuGet is not the hash of the file. So *fill* cannot verify a NuGet package, and only `dotnet restore --locked-mode` in the build does. npm and Maven files are verified in *fill* and again in the build.

### What the list accepts

| Stack | Works | Refused, with a message | Not copied |
|---|---|---|---|
| npm | Numbers with `^`, `~`, `>=1 <2`, `3.x` and `*`. The four kinds of dependencies, `overrides` and workspaces | A Git, URL, file or alias source. A tag such as `latest`. A workspace outside the repo | Scripts, `.npmrc` and every other field |
| NuGet | `PackageReference`, `ProjectReference`, `Directory.Packages.props`, `Directory.Build.props`, and the SDKs `Microsoft.NET.Sdk`, `.Web`, `.Razor` and `.Worker` | An SDK from a package. A condition on a reference. A property or a function of MSBuild in a name or a version | Targets, imports, `nuget.config`, `global.json` |
| Maven | A parent, modules, a BOM, managed versions, exclusions, plugins and their dependencies. A property in a version, and `${project.groupId}` in a name | A repository, an extension, a system path, a SNAPSHOT from outside the repo, a property that neither the POM nor its parents in the repo set | Profiles, the configuration and the executions of plugins, `.mvn/` |

The tables come from the files that *resolve* gets, so they show every value. For Maven, *list* writes the value in place of each property. A property with a name that ends with `.version` and a number as its value is also copied, because it can replace a version of a parent from the registry. For another value, the list has a note.

If a module sets a property that its parent uses for a version, the parent keeps its own value. Then the offline build can miss a file.

A POM is the parent of a module only when `relativePath` names its file and `<parent>` names its coordinates, as in Maven. Any other parent comes from the registry.

What is not copied has no effect in *resolve*. If the build needs it to find a package, the offline build fails and names the package. For Maven, add an artifact that only a plugin configuration names as a dependency of this plugin.

*fill* takes the optional npm packages for Linux on x64 with glibc, and no others.

### Names

The store has two kinds of files:

- `<lock files>.tar` holds the packages, in the directory `npm`, `nuget` or `m2`.
- `requests/<manifests>-<lock files of the base commit>.tar` holds the new lock files.

The name of a set of files is a SHA-256. `task-deps` in the images of the stacks must give the same names. The rule:

1. Take the files of the commit that match the table.
2. Sort the paths by their bytes (`LC_ALL=C`).
3. Write one line for each file, as `sha256sum` does: the hash of the content, two spaces and the path.
4. The name is the SHA-256 of these lines. No file gives the SHA-256 of an empty input.

| Stack | Manifests | Lock files |
|---|---|---|
| node | `package.json` in each directory | `package-lock.json` in each directory |
| dotnet | `*.csproj`, `*.fsproj`, `*.vbproj`, `Directory.Build.props`, `Directory.Packages.props` in each directory | `packages.lock.json` in each directory |
| java | `pom.xml` in each directory | `.mvn/checksums/checksums.sha256` in the root |

`tests/task-stacks/archive-names.json` has an example for each stack.

### Settings

| Input | Meaning |
|---|---|
| `developers` | The GitLab user IDs of the people who can approve. Empty means nobody. |
| `stack`, `stack-image` | The stack of the repo and its image. The image needs `python3`, `bash`, `tar` and `base64`. |
| `registry-url` | The registry that *resolve* and *fill* read, without a login. For NuGet, it is the address of `index.json`, and the packages must be on the same host. |
| `store-read-url`, `store-upload-url` | The directory of the store for a read and for an upload, each with a `/` at the end. |
| `max-package-bytes` | The size of all packages of one archive together. The default is 2 GiB. |
| `resolve-sandbox` | The command in front of the package manager. See below. |

The store must answer a GET and a HEAD without a login, with 200 or 404. It must answer a PUT with 201, and with 409 when the name is taken. **A writer must not be able to replace a file**, because its name is the proof of the approval.

`ca-file` has no effect on the package managers in *resolve*. If the registry has a private CA, add the CA to the image of the stack.

### The sandbox of resolve

*resolve* starts `<resolve-sandbox> <directory> bash -c <script>`. The sandbox comes from you, for example as a mounted script. It must:

- copy the directory and run the command in the copy, as a user with no right to read the files of the job
- set `HOME` and `TMPDIR` to directories that the command can write
- keep the network of the pod, and let the command read `/proc`
- write the output of the command to its own output, and end with the exit code of the command

It gets only the variables `PATH` and `LANG`. If it needs another one, put it in the input: `env NAME=value bash /path/to/sandbox.sh`.

*resolve* does not read this output. *fill* verifies the lock files in it as hostile data.

### Test with the real package managers

`make test-packages` takes a sample project of each stack from the list to a build without a network. It needs Docker and the public registries, so CI does not run it. Run it in these cases:

- You change a module of a stack, *resolve* or *fill*.
- The image of a stack gets a new release of npm, .NET or Maven.

### What a job prints

GitLab Runner takes a JSON object in the log of a job as its exit code. So text of a branch could turn a failed job green. Every message goes through `log.py`, which writes `(` for each `{`. The later jobs trust no state of an earlier job, but verify its files.

## Clean-up

`task-tools clean-up` closes a task when one of these is true:

- The merge request of the bot is merged, and no other one of the bot for the branch is open. GitLab locks a merge request while it merges. This does not count.
- The merge request of the bot was closed without a merge, and the ticket got a notice at least `closed-hours` (24) ago. The first run that sees the close writes this notice. Every Developer can close a merge request, so open it again to keep the task.
- The task is past `expiresAt` of its record. `max-days` sets this at the start. The gate refuses it from that moment, also when no clean-up runs.
- Nobody used it for `max-idle-days` (14), and the ticket got a notice at least `notice-days` (3) before.
- Its actor is gone.

To close a task, the clean-up deletes the record first, then the actor. Agent Substrate deletes the snapshots with the actor. It also removes an actor with the name of a task, when no record has the ID of this task and the actor is older than 1 hour. It touches no other actor. If a record does not name an actor of a task, the clean-up deletes nothing and reports a failure.

When the ticket is deleted, the notices go to the audit issue.

**The last use** is `metadata.updateTime` of the actor. Agent Substrate sets it on each resume and each suspend. An actor that is not suspended is in use. So the count starts when the idle suspend stops the actor. An open tab does not count as use, because it does not wake an actor.

### The schedule

A schedule stops when its owner is blocked or leaves. So make a service account and let it own the schedule. GitLab has service accounts on the free tier from release 18.11, but the image `gitlab-ce` 18.11.0 does not have them. Without them, use a normal user that belongs to the platform team. The owner needs the right to merge into `main` of the control project.

### The alert

A run with no failure renews the Lease `<instance>-task-clean-up` in the namespace of the instance. [kube-state-metrics](https://github.com/kubernetes/kube-state-metrics) shows its time as `kube_lease_renew_time`. The alert `TaskCleanUpStopped` fires when the time is older than a day or missing. One task that cannot be closed also stops the renewal.

1. Copy `clean-up-alert.yaml` and set the names of your instance.
2. Set the subject of the RoleBinding to the account of the clean-up runner. It needs `get` and `patch` on this one Lease.
3. Verify that your kube-state-metrics reads Leases. This is its default. Also verify that Prometheus keeps the label `namespace` of the metric (`honorLabels: true`).

## Audit record

`start` writes a note on the audit issue: the requester, the ticket, its text, the hash of the text, the base commit, the model and the image digest. The publish adds the merge request, and the clean-up adds the reason of the end. The record of a task is gone after the task closes, but these notes stay.

**The audit issue must be confidential**, because it holds the text of every ticket, also of a confidential one. `start` refuses when it is not. The text is one line of JSON in a code block. So a quick action, a mention or Markdown in a ticket has no effect there. `start` refuses a ticket when this line has more than 500,000 bytes in a call to the API. To read the text, copy the line into `jq -r .`.

The notes are not on the ticket alone, because the author of an issue can delete it with all its notes. Only a Maintainer or an Owner of the repo can change a note of another person, and GitLab then shows that it was edited. GitLab allows 5000 notes on an issue. Open a new audit issue before that.

## The step rebuild

`task-tools rebuild` turns the Git bundle of an actor into one clean commit. It has no credential and no network. It checks nothing out and runs no hook.

It reads:

| File | From | Content |
|---|---|---|
| `base/baseCommit` | The step *base* | The base commit of the task |
| `base/pack` | The step *base* | A Git pack with this commit and its files, with no history |
| `fetch/bundle` | The step *fetch* | The bundle of the actor |

It writes `rebuild/pack`: the new commit and the objects that the base does not have. The commit has the base as its only parent, a fixed author and a fixed message. The commits of the actor stay behind.

### Accepted changes

- The bundle has one ref, `refs/heads/task`, and one prerequisite, the base commit.
- Each change adds, changes or deletes a regular file. A new file is not executable. The mode of a file does not change.
- Each path is on the list of allowed paths.

It refuses these paths, also when the list allows them:

- a hidden file or directory, except `.mvn/checksums/checksums.sha256` when each line is a SHA-256 and a path. Examples are `.gitlab-ci.yml`, `.gitattributes`, `.gitmodules`, `.github` or `.claude`
- `CODEOWNERS`, `*.gitlab-ci.yml` and the rules of agents, such as `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md` and `CONVENTIONS.md`, in upper or lower case
- a name with a character that is not a letter, a digit or one of `_ @ + . -`. So no name has a meaning in a shell or in Make, and none can look like a protected one.
- a name that Windows keeps for a device, such as `nul` or `con.txt`, a name over 255 characters and a path over 1024 characters
- a new path that differs from another one only in upper and lower case
- a new empty directory

A person must change such a file by hand. A protected file in the base is no problem when it does not change. All that did not change stays exactly as it is in the base. The log names the rule and the number of paths, not the paths.

**If the CI file of the repo includes local files, put each of them in `TASK_PROTECTED_PATHS`.** The program does not read your CI file, so it cannot find them. The same is true for a script that your CI runs with a credential.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `TASK_ALLOWED_PATHS` | `docs/** src/** tests/**` | Glob patterns, with a space between them. `**` matches any number of directories. |
| `TASK_PROTECTED_PATHS` | none | More paths to refuse, in upper or lower case. |
| `TASK_MAX_BUNDLE_BYTES` | 20971520 | The size of the bundle. |
| `TASK_MAX_OBJECTS` | 20000 | The number of objects in the bundle. |
| `TASK_MAX_BLOB_BYTES` | 1048576 | The size of each object, also in an older commit of the actor. |
| `TASK_MAX_CHANGES` | 1000 | The number of changed files. |
| `TASK_MAX_TOTAL_BYTES` | 20971520 | The size of all changed files together. A content that is in two files counts twice. |
| `TASK_CPU_SECONDS` | 120 | CPU time of each process. |
| `TASK_MEMORY_BYTES` | 2147483648 | Memory of each process. |
| `TASK_FILE_BYTES` | 1073741824 | The size of each file on disk. The runner must limit the disk of the pod. |

### Isolation

A NetworkPolicy cannot take all network from this step: the pod of a job needs GitLab for its artifacts. The shell of the job also holds the token of the job, and it has the same user. So the program puts two filters of the kernel on itself before it reads the bundle:

- **seccomp:** no process can open a socket.
- **Landlock:** the processes can read `base/`, `fetch/` and the system, and write only `rebuild/` and a temporary directory. They cannot trace or read a process outside, such as the shell of the job.

The program stops when a filter does not work. There is no way to turn this off. The log shows the version of Landlock.

Two things stay possible. Both can only make this job fail:

- The processes can send a signal to the shell of the job, and change the mode and the time of the files of the job.
- With version 1 or 2 of Landlock (Linux before 6.2), they can also make files of the job empty. They still cannot read or write them.

The node needs:

- Linux 5.13 or later with Landlock turned on. Verify that `landlock` is in `/sys/kernel/security/lsm`.
- A container runtime that allows the calls of Landlock. The default seccomp profile of containerd and Docker does. gVisor has no Landlock.
- A native image. Under the emulation of another architecture (QEMU), the filters do not load, so the program refuses to run. This is expected.
