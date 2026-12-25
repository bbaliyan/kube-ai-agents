"""Takes the network away from this process and its children, for good.

The pod of a CI job needs GitLab for its artifacts, and all its containers share one network. So a NetworkPolicy cannot
take the network from the step that reads hostile data. A seccomp filter can, and it needs no privilege.
"""

import errno
import resource
import socket

import seccomp

from .errors import Refused

# A socket, the other ways to get one, and the ways into the memory of another process of the job.
DENIED = (
    "socket", "connect", "io_uring_setup", "pidfd_getfd",
    "ptrace", "process_vm_readv", "process_vm_writev",
)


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
