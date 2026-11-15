"""Path confinement and shell-free process execution helpers."""

from __future__ import annotations

import sys

import pytest

from sakkath.errors import ToolExecutionError
from sakkath.system.paths import display_path, resolve_within, workspace_root
from sakkath.system.shell import (
    is_allowed,
    normalize_program,
    run_process,
    validate_argv,
)
from sakkath.tools.types import ToolContext


def _ctx(root, settings=None):
    return ToolContext(
        correlation_id="c", initiated_by="system", settings=settings,
        call_id="call", workspace_root=str(root),
    )


def test_resolve_within_confines_to_workspace(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    inside = resolve_within(root, "notes/today.txt")
    assert inside == (root / "notes" / "today.txt").resolve()

    with pytest.raises(ToolExecutionError):
        resolve_within(root, "../outside.txt")
    with pytest.raises(ToolExecutionError):
        resolve_within(root, str(tmp_path / "outside.txt"))
    with pytest.raises(ToolExecutionError):
        resolve_within(root, "")


def test_display_path_and_workspace_root(tmp_path, settings):
    root = tmp_path / "ws"
    root.mkdir()
    file_path = root / "a.txt"
    assert display_path(root, file_path) == "a.txt"
    assert workspace_root(_ctx(root, settings)) == root.resolve()


def test_shell_program_normalisation_and_allowlist():
    assert normalize_program("C:/Tools/Python.EXE") == "python"
    assert normalize_program("git") == "git"
    allow = ["python", "git", "node.exe"]
    assert is_allowed("PYTHON.EXE", allow)
    assert not is_allowed("powershell", allow)


def test_validate_argv_rejects_unsafe_inputs():
    program, args = validate_argv("git", ["status", "--short"])
    assert program == "git" and args == ["status", "--short"]

    with pytest.raises(ToolExecutionError):
        validate_argv("", [])
    with pytest.raises(ToolExecutionError):
        validate_argv("git", "status")
    with pytest.raises(ToolExecutionError):
        validate_argv("git", ["bad\x00arg"])
    with pytest.raises(ToolExecutionError):
        validate_argv("git", [str(index) for index in range(40)])
    with pytest.raises(ToolExecutionError):
        validate_argv("git", [object()])


async def test_run_process_executes_without_a_shell(tmp_path):
    result = await run_process(
        sys.executable, ["-c", "print('hello from sakkath')"], cwd=str(tmp_path))
    assert result["returncode"] == 0
    assert "hello from sakkath" in result["stdout"]
    assert result["stderr"] == ""


async def test_run_process_missing_executable_is_reported(tmp_path):
    with pytest.raises(ToolExecutionError):
        await run_process("definitely-not-a-real-binary-xyz", [], cwd=str(tmp_path))
