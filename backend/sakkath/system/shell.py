"""Safe, shell-free process execution for the ``run_command`` tool.

No ``shell=True`` and no string interpolation: the caller passes an argv list,
the executable must be on the configured allow-list, and the working directory
stays inside the SAKKATH workspace.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from sakkath.errors import ToolExecutionError
from sakkath.tools.builtin._util import resolve_executable

_MAX_ARGS = 32
_MAX_ARG_LEN = 4000


def normalize_program(name: str) -> str:
    base = Path(str(name).strip()).name.lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def is_allowed(program: str, allowlist: list[str]) -> bool:
    allowed = {normalize_program(item) for item in allowlist if str(item).strip()}
    return normalize_program(program) in allowed


def validate_argv(program: object, args: object) -> tuple[str, list[str]]:
    if not isinstance(program, str) or not program.strip():
        raise ToolExecutionError("program is required")
    if len(program) > 260 or any(ch in program for ch in "\x00\r\n"):
        raise ToolExecutionError("invalid program name")
    if args is None:
        items: list[object] = []
    elif isinstance(args, list):
        items = args
    else:
        raise ToolExecutionError("args must be an array of strings")
    if len(items) > _MAX_ARGS:
        raise ToolExecutionError(f"too many arguments (max {_MAX_ARGS})")
    cleaned: list[str] = []
    for item in items:
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            item = str(item)
        if not isinstance(item, str):
            raise ToolExecutionError("every argument must be a string")
        if len(item) > _MAX_ARG_LEN:
            raise ToolExecutionError("argument too long")
        if "\x00" in item:
            raise ToolExecutionError("argument contains a null byte")
        cleaned.append(item)
    return program, cleaned


async def run_process(
    program: str,
    args: list[str],
    *,
    cwd: str,
    timeout_s: float = 30.0,
    max_output: int = 64_000,
) -> dict[str, object]:
    resolved = resolve_executable(program)
    if not resolved:
        raise ToolExecutionError(f"executable not found on PATH: {program!r}")
    workdir = Path(cwd).expanduser().resolve()
    if not workdir.is_dir():
        raise ToolExecutionError("working directory does not exist")

    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")

    try:
        proc = await asyncio.create_subprocess_exec(
            resolved,
            *args,
            cwd=str(workdir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        raise ToolExecutionError(f"could not start process: {exc}") from exc

    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=max(1.0, float(timeout_s)))
    except asyncio.TimeoutError as exc:
        proc.kill()
        try:
            await proc.wait()
        except Exception:  # pragma: no cover
            pass
        raise ToolExecutionError(
            f"command timed out after {timeout_s:.0f}s") from exc

    def _decode(raw: bytes) -> tuple[str, bool]:
        text = raw.decode("utf-8", errors="replace")
        if len(text) > max_output:
            return text[:max_output], True
        return text, False

    out_text, out_cut = _decode(stdout)
    err_text, err_cut = _decode(stderr)
    return {
        "program": resolved,
        "returncode": proc.returncode,
        "stdout": out_text,
        "stderr": err_text,
        "truncated": out_cut or err_cut,
    }
