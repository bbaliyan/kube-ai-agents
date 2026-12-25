# Task pipelines

These are the GitLab pipelines of the agent type `task`. Everything that comes from an actor is hostile. The code of each step is in the image `images/task-tools`, so a job checks nothing out.

## Publish: rebuild

`task-tools rebuild` turns the Git bundle of an actor into one clean commit. It has no credential and no network. It checks nothing out and runs no hook.

It reads:

| File | From | Content |
|---|---|---|
| `base/commit` | The step *base* | The base commit of the task |
| `base/pack` | The step *base* | A Git pack with this commit and its files, with no history |
| `fetch/bundle` | The step *fetch* | The bundle of the actor |

It writes `rebuild/pack`: the new commit and the objects that the base does not have. The commit has the base as its only parent, a fixed author and a fixed message. The commits of the actor stay behind.

### What it accepts

- The bundle has one ref, `refs/heads/task`, and one prerequisite, the base commit.
- Each change adds, changes or deletes a regular file. A new file is not executable. The mode of a file does not change.
- Each path is on the list of allowed paths.

It refuses these paths, also when the list allows them:

- a hidden file or directory, such as `.gitlab-ci.yml`, `.gitattributes`, `.gitmodules`, `.github` or `.claude`
- `CODEOWNERS`, `*.gitlab-ci.yml` and the rules of agents, such as `AGENTS.md` and `CLAUDE.md`, in upper or lower case
- a path with a character that is not in a short ASCII list. No Unicode name can then look like a protected one.

A protected file in the base is no problem when it does not change. The log names the rule and the number of paths, not the paths.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `TASK_ALLOWED_PATHS` | `docs/** src/** tests/**` | Glob patterns, with a space between them. `**` matches any number of directories. |
| `TASK_PROTECTED_PATHS` | none | More paths to refuse, in upper or lower case. |
| `TASK_MAX_BUNDLE_BYTES` | 20971520 | The size of the bundle. |
| `TASK_MAX_OBJECTS` | 20000 | The number of objects in the bundle. |
| `TASK_MAX_BLOB_BYTES` | 1048576 | The size of each object, also in an older commit of the actor. |
| `TASK_CPU_SECONDS` | 120 | CPU time of each process. |
| `TASK_MEMORY_BYTES` | 2147483648 | Memory of each process. |
| `TASK_FILE_BYTES` | 1073741824 | The size of each file on disk. The runner must limit the disk of the pod. |

### The network

A NetworkPolicy cannot take all network from this step: the pod of a job needs GitLab for its artifacts. So the program puts a seccomp filter on itself before it reads the bundle. After that, no process that it starts can open a socket. The program stops when the filter does not work.
