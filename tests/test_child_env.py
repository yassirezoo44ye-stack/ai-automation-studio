"""Child processes for user/project/plugin code get an allowlisted env."""
from __future__ import annotations

import ast
import asyncio
import inspect
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.core import child_env as child_env_module
from app.core.child_env import child_env, docker_cli_env

APP = Path(__file__).resolve().parents[1] / "app"


def test_server_secrets_are_not_inherited():
    fake = {
        "PATH": "/usr/bin", "HOME": "/home/app", "LANG": "C.UTF-8",
        "DATABASE_URL": "postgresql://secret", "SESSION_SECRET": "s3cret",
        "ANTHROPIC_API_KEY": "k", "STRIPE_SECRET_KEY": "k",
        "NODE_OPTIONS": "--require=/tmp/evil.js", "PYTHONPATH": "/tmp/evil",
        "LD_PRELOAD": "/tmp/evil.so",
    }
    with patch.dict("os.environ", fake, clear=True):
        env = child_env({"PORT": 8123})
    assert env == {"PATH": "/usr/bin", "HOME": "/home/app", "LANG": "C.UTF-8", "PORT": "8123"}


def test_runtime_process_env_uses_the_allowlist():
    from app.runtime import process
    with patch.dict("os.environ", {"PATH": "/bin", "SESSION_SECRET": "s"}, clear=True):
        env = process._build_env({"X": "1"})
    assert "SESSION_SECRET" not in env
    assert env["PATH"] == "/bin" and env["X"] == "1"


def _ctx(ws: Path) -> SimpleNamespace:
    events: list = []
    return SimpleNamespace(
        execution_id="x", workspace=ws, events=events, emit=events.append,
        report=SimpleNamespace(), port=None, pid=None,
        sandbox=SimpleNamespace(paths=None),
    )


def test_python_runtime_script_cannot_see_server_secrets(tmp_path, monkeypatch):
    from app.execution.platform.runtimes.python_rt import PythonRuntime
    monkeypatch.setenv("SESSION_SECRET", "dummy-canary")
    (tmp_path / "main.py").write_text("import os; print('seen=' + str(os.environ.get('SESSION_SECRET')))")
    ctx = _ctx(tmp_path)
    asyncio.run(PythonRuntime()._run_script(ctx, sys.executable, tmp_path, "main.py"))
    assert "seen=None" in [getattr(e, "line", "") for e in ctx.events]


def test_npm_environment_has_no_server_secrets(monkeypatch):
    from app.execution.js_runtime.phases import _npm_env
    monkeypatch.setenv("SESSION_SECRET", "dummy-canary")
    env = _npm_env()
    assert "SESSION_SECRET" not in env
    assert env["npm_config_cache"]


def test_docker_cli_gets_its_own_settings_but_no_secrets():
    with patch.dict("os.environ", {"PATH": "/bin", "DOCKER_HOST": "tcp://d", "DATABASE_URL": "s"}, clear=True):
        assert docker_cli_env() == {"PATH": "/bin", "DOCKER_HOST": "tcp://d"}


def test_every_child_process_declares_its_environment():
    """A call without env= silently inherits every server secret."""
    missing = []
    for path in APP.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            owner = node.func.value
            spawns = node.func.attr in ("create_subprocess_exec", "create_subprocess_shell") or (
                isinstance(owner, ast.Name) and owner.id == "subprocess"
                and node.func.attr in ("run", "Popen", "call", "check_call", "check_output"))
            # `**kwargs` (keyword.arg is None) can't be checked statically.
            if spawns and not any(k.arg in ("env", None) for k in node.keywords):
                missing.append(f"{path.relative_to(APP)}:{node.lineno}")
        if path.name != "child_env.py":
            assert "**os.environ" not in source and "dict(os.environ)" not in source, path
    assert missing == []


@pytest.mark.skipif(sys.platform != "linux", reason="uses /proc")
@pytest.mark.parametrize("protected", [False, True])
def test_child_cannot_read_the_server_environment_through_proc(protected):
    child = (
        "import os\n"
        "try: print(b'CANARY=dummy' in open(f'/proc/{os.getppid()}/environ', 'rb').read())\n"
        "except PermissionError: print('denied')"
    )
    server = inspect.getsource(child_env_module) + (
        f"\nimport subprocess\nif {protected}: assert protect_server_process()\n"
        f"print(subprocess.run([sys.executable, '-c', {child!r}], env=child_env(),"
        " capture_output=True, text=True).stdout.strip())"
    )
    # root bypasses the check, so drop to an unprivileged user there.
    as_user = {"user": 65534, "group": 65534, "extra_groups": []} if os.getuid() == 0 else {}
    python = "/usr/bin/python3" if as_user else sys.executable
    out = subprocess.run([python, "-c", server], env={"PATH": os.environ["PATH"], "CANARY": "dummy"},
                         cwd="/", capture_output=True, text=True, timeout=30, **as_user)
    if not protected and out.stdout.strip() == "denied":
        pytest.skip("this host already blocks reading another process's environment")
    assert out.stdout.strip() == ("denied" if protected else "True"), out.stderr
