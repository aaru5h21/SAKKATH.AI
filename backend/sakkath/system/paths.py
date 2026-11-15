"""Workspace-confined path resolution for file tools."""

from __future__ import annotations

from pathlib import Path

from sakkath.errors import ToolExecutionError


def workspace_root(ctx) -> Path:
    root = getattr(ctx, "workspace_root", None)
    if not root:
        settings = getattr(ctx, "settings", None)
        if settings is not None:
            root = getattr(getattr(settings, "security", None), "workspace_root", None)
    return Path(root or ".").expanduser().resolve()


def resolve_within(root: str | Path, value: str) -> Path:
    """Resolve ``value`` inside ``root``; reject absolute/traversal escapes."""
    if not isinstance(value, str) or not value.strip():
        raise ToolExecutionError("path is empty")
    base = Path(root).expanduser().resolve()
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ToolExecutionError(
            "path escapes the workspace root; only the SAKKATH workspace is writable") from exc
    return resolved


def display_path(root: str | Path, path: Path) -> str:
    base = Path(root).expanduser().resolve()
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return str(path)
