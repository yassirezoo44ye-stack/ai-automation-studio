"""Minimal environment for processes that run user, project or plugin code.

Child processes used to start from a copy of the server's os.environ, so any
project script, build step or plugin could read DATABASE_URL, SESSION_SECRET
(which signs every user's session) and provider/Stripe keys, and from there
reach every tenant's data. Only what a toolchain needs to run is passed on.

Variables that change how an interpreter loads code (NODE_OPTIONS,
PYTHONPATH, PYTHONSTARTUP, LD_PRELOAD, …) are deliberately not forwarded, so
a value planted in the server environment can't run inside other users'
processes either.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys

log = logging.getLogger(__name__)

# Exact names a build/run toolchain may legitimately need.
_ALLOWED = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL",
    "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ", "TERM",
    "TMPDIR", "TEMP", "TMP",
    "JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT", "GRADLE_USER_HOME",
    "NODE_ENV", "PYTHONUNBUFFERED", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE",
    # Windows essentials (dev machines)
    "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT",
    "APPDATA", "LOCALAPPDATA", "USERPROFILE", "PROGRAMFILES", "ProgramFiles",
})


# How the docker CLI finds its daemon. Not given to project code.
_DOCKER_CLI = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")

_PR_SET_DUMPABLE = 4


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return an allowlisted copy of the server environment plus `extra`."""
    env = {k: v for k, v in os.environ.items() if k in _ALLOWED}
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


def docker_cli_env() -> dict[str, str]:
    """Environment for the docker CLI. A project's compose file can interpolate
    ${VAR} from it, so it must not hold server secrets either."""
    return child_env({k: os.environ[k] for k in _DOCKER_CLI if k in os.environ})


def protect_server_process() -> bool:
    """Stop child processes from reading this process's environment and memory.

    An allowlisted child environment is not enough on its own: children run as
    the same OS user, and Linux lets a process read /proc/<pid>/environ and
    /proc/<pid>/mem of another process of that user. Marking the server
    non-dumpable closes both (and ptrace). The flag resets on exec, so children
    are unaffected. Returns whether it took effect; no-op off Linux.
    """
    if sys.platform != "linux":
        return False
    try:
        ok = ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        ok = False
    if not ok:
        log.warning("could not protect the server process from its children")
    return ok
