"""Cuts the step that reads hostile data off from the rest of its job.

The pod of a CI job needs GitLab for its artifacts, and all its containers share one network. The shell of the job is
the parent of this program, has the same user and holds the token of the job. So a NetworkPolicy is not enough. Two
filters of the kernel do it, and neither needs a privilege:

- Landlock, through setpriv: the program reads and writes only the listed directories. A process in a Landlock domain
  also cannot trace a process outside it or read its environment.
- seccomp: no socket.

`enter` starts the program again behind Landlock with a small environment. There is no fallback: setpriv stops when the
kernel does not know a right that it asks for, and the program checks the result before it reads the bundle.
"""

import errno
import os
import resource
import socket
import sys
import tempfile

import seccomp

from .errors import Refused

# A socket, the other ways to get one, and the ways into another process.
DENIED = (
    "socket", "connect", "io_uring_setup", "pidfd_getfd",
    "ptrace", "process_vm_readv", "process_vm_writev",
)

READ = "read-file,read-dir"
WRITE = f"{READ},write-file,truncate,make-reg,make-dir,remove-file,remove-dir,refer"


def enter(step, read, write):
    """Returns in the isolated process. `write` is the only directory of the job that it can change."""
    if "TASK_WORK" in os.environ:
        limit_and_check()
        return
    work = tempfile.mkdtemp()
    os.makedirs(write, exist_ok=True)
    rules = [
        (f"{READ},execute", "/usr"), (READ, "/etc"), ("read-file,write-file", "/dev/null"), ("read-file", "/dev/urandom"),
        *((READ, path) for path in read), (WRITE, write), (WRITE, work),
    ]
    command = ["setpriv", "--no-new-privs", "--landlock-access", "fs"]
    for access, path in rules:
        command += ["--landlock-rule", f"path-beneath:{access}:{os.path.abspath(path)}"]
    kept = {name: value for name, value in os.environ.items() if name.startswith("TASK_") and "TOKEN" not in name}
    sys.stdout.flush()
    os.execvpe(
        command[0], [*command, "/usr/local/bin/task-tools", step],
        kept | {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": work, "TMPDIR": work, "TASK_WORK": work})


def limit_and_check():
    drop_network()
    # Landlock allows no part of /proc, so the environment of the parent is out of reach. Without Landlock this opens.
    try:
        os.close(os.open("/proc/self/stat", os.O_RDONLY))
    except PermissionError:
        return
    raise Refused("the file system filter does not work here")


def drop_network():
    rules = seccomp.SyscallFilter(defaction=seccomp.ALLOW)
    for name in DENIED:
        rules.add_rule(seccomp.ERRNO(errno.EPERM), name)
    rules.load()
    try:
        socket.socket().close()
    except PermissionError:
        return
    raise Refused("the network filter does not work here")


def limit_resources(cpu_seconds, memory_bytes, file_bytes):
    """Limits for each process. The runner limits the pod."""
    for kind, value in (
        (resource.RLIMIT_CPU, cpu_seconds),
        (resource.RLIMIT_AS, memory_bytes),
        (resource.RLIMIT_FSIZE, file_bytes),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(kind, (value, value))
