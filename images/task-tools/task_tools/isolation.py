"""Cuts the step that reads hostile data off from the rest of its job.

The pod of a CI job needs GitLab for its artifacts, and all its containers share one network. The shell of the job is
the parent of this program, has the same user and holds the token of the job. So a NetworkPolicy is not enough. Two
filters of the kernel do it, and neither needs a privilege:

- Landlock, through setpriv: the program reads and writes only the listed directories. A process in a Landlock domain
  also cannot trace a process outside it or read its environment.
- seccomp: no socket.

`enter` starts the program again behind Landlock with a small environment. Without Landlock it refuses to run, and the
program checks the result before it reads the bundle.
"""

import ctypes
import errno
import os
import resource
import socket
import sys
import tempfile

import seccomp

from . import settings
from .errors import Refused
from .log import say

# A socket, the other ways to get one, and the ways into another process.
DENIED = (
    "socket", "connect", "io_uring_setup", "pidfd_getfd",
    "ptrace", "process_vm_readv", "process_vm_writev",
)

READ = "read-file,read-dir"
WRITE = f"{READ},write-file,make-reg,make-dir,remove-file,remove-dir,refer,truncate"

# The rights by the version of Landlock that brought them. The kernel refuses a right that it does not know. The name
# `fs` alone means every right that this setpriv knows, so a new setpriv would need a newer kernel.
RIGHTS = (
    (1, f"execute,{READ},write-file,remove-dir,remove-file"),
    (1, "make-char,make-dir,make-reg,make-sock,make-fifo,make-block,make-sym"),
    (2, "refer"),
    (3, "truncate"),
)
LANDLOCK_CREATE_RULESET, LANDLOCK_CREATE_RULESET_VERSION = 444, 1


def landlock_version():
    libc = ctypes.CDLL(None)
    size, flags = ctypes.c_size_t(0), ctypes.c_uint32(LANDLOCK_CREATE_RULESET_VERSION)
    return libc.syscall(ctypes.c_long(LANDLOCK_CREATE_RULESET), None, size, flags)


def enter(step, read, write):
    """Returns in the isolated process. `write` is the only directory of the job that it can change."""
    if "TASK_WORK" in os.environ:
        limit_and_check()
        return
    version = landlock_version()
    if version < 1:
        raise Refused("this kernel has no Landlock, so this step cannot be isolated")
    say(f"Landlock version {version}")
    rights = [right for since, names in RIGHTS if since <= version for right in names.split(",")]
    work = tempfile.mkdtemp()
    os.makedirs(write, exist_ok=True)
    rules = [
        (f"{READ},execute", "/usr"), (READ, "/etc"), ("read-file,write-file", "/dev/null"), ("read-file", "/dev/urandom"),
        *((READ, path) for path in read), (WRITE, write), (WRITE, work),
    ]
    command = ["setpriv", "--no-new-privs", "--landlock-access", f"fs:{','.join(rights)}"]
    for access, path in rules:
        known = ",".join(right for right in access.split(",") if right in rights)
        command += ["--landlock-rule", f"path-beneath:{known}:{os.path.abspath(path)}"]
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


def limit_job():
    limit_resources(
        settings.number("TASK_CPU_SECONDS", 120),
        settings.number("TASK_MEMORY_BYTES", 2 << 30),
        settings.number("TASK_FILE_BYTES", 1 << 30),
    )


def limit_resources(cpu_seconds, memory_bytes, file_bytes):
    """Limits for each process. The runner limits the pod."""
    for kind, value in (
        (resource.RLIMIT_CPU, cpu_seconds),
        (resource.RLIMIT_AS, memory_bytes),
        (resource.RLIMIT_FSIZE, file_bytes),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(kind, (value, value))
