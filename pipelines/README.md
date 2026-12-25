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
