"""Workspace-confined file tools.

Reads are cheap and safe; every mutation asks for confirmation. Paths are
resolved against ``security.workspace_root`` and may not escape it (absolute
paths outside the workspace and ``..`` traversal are rejected).
"""

from __future__ import annotations

import asyncio
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from sakkath.errors import ToolExecutionError
from sakkath.system.paths import display_path, resolve_within, workspace_root
from sakkath.tools.registry import ToolRegistry
from sakkath.tools.types import PermissionLevel, ToolContext, ToolResult, ToolSpec

_MAX_LIST = 200


def _root(ctx: ToolContext) -> Path:
    return workspace_root(ctx)


def _limits(ctx: ToolContext) -> tuple[int, int]:
    tools = getattr(getattr(ctx, "settings", None), "tools", None)
    read = int(getattr(tools, "max_read_bytes", 200_000))
    write = int(getattr(tools, "max_write_bytes", 1_000_000))
    return read, write


async def _list_files(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    root = _root(ctx)
    target = resolve_within(root, str(args.get("path", ".") or "."))
    if not target.exists():
        raise ToolExecutionError(f"path does not exist: {display_path(root, target)}")

    def work() -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        truncated = False
        if target.is_file():
            stat = target.stat()
            entries.append({
                "name": target.name,
                "path": display_path(root, target),
                "type": "file",
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(
                    timespec="seconds"),
            })
            return {"path": display_path(root, target), "entries": entries,
                    "truncated": False}
        for index, child in enumerate(sorted(target.iterdir(), key=lambda p: p.name.lower())):
            if index >= _MAX_LIST:
                truncated = True
                break
            try:
                stat = child.stat()
            except OSError:
                continue
            entries.append({
                "name": child.name,
                "path": display_path(root, child),
                "type": "dir" if child.is_dir() else "file",
                "size": None if child.is_dir() else stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(
                    timespec="seconds"),
            })
        return {"path": display_path(root, target), "entries": entries,
                "truncated": truncated}

    try:
        data = await asyncio.to_thread(work)
    except OSError as exc:
        raise ToolExecutionError(f"could not list directory: {exc}") from exc
    return ToolResult.success(data)


async def _read_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    root = _root(ctx)
    target = resolve_within(root, str(args.get("path", "")))
    if not target.exists():
        raise ToolExecutionError(f"file does not exist: {display_path(root, target)}")
    if target.is_dir():
        raise ToolExecutionError("path is a directory; use list_files")
    max_bytes, _ = _limits(ctx)
    try:
        offset = int(args.get("offset", 0) or 0)
    except (TypeError, ValueError):
        offset = 0
    offset = max(0, offset)

    def work() -> dict[str, Any]:
        with target.open("rb") as handle:
            if offset:
                handle.seek(offset)
            raw = handle.read(max_bytes + 1)
        binary = b"\x00" in raw[:1024]
        truncated = len(raw) > max_bytes
        raw = raw[:max_bytes]
        return {
            "path": display_path(root, target),
            "size": target.stat().st_size,
            "offset": offset,
            "bytes": len(raw),
            "truncated": truncated,
            "binary": binary,
            "text": "" if binary else raw.decode("utf-8", errors="replace"),
        }

    try:
        data = await asyncio.to_thread(work)
    except OSError as exc:
        raise ToolExecutionError(f"could not read file: {exc}") from exc
    if data["binary"]:
        raise ToolExecutionError(
            "file looks binary; refusing to return it as text")
    return ToolResult.success(data)


async def _write_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    root = _root(ctx)
    target = resolve_within(root, str(args.get("path", "")))
    content = args.get("content")
    if not isinstance(content, str):
        raise ToolExecutionError("content must be a string")
    _, max_bytes = _limits(ctx)
    encoded = content.encode("utf-8")
    if len(encoded) > max_bytes:
        raise ToolExecutionError(f"content too large (max {max_bytes} bytes)")

    mode = str(args.get("mode", "overwrite")).lower()
    if mode not in {"overwrite", "append"}:
        raise ToolExecutionError("mode must be overwrite or append")
    if target.exists() and target.is_dir():
        raise ToolExecutionError("path is a directory")

    def work() -> int:
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "append":
            handle = target.open("a", encoding="utf-8", newline="")
        else:
            handle = target.open("w", encoding="utf-8", newline="")
        with handle:
            handle.write(content)
        return len(encoded)

    try:
        written = await asyncio.to_thread(work)
    except OSError as exc:
        raise ToolExecutionError(f"could not write file: {exc}") from exc
    return ToolResult.success({
        "path": display_path(root, target),
        "bytes": written,
        "mode": mode,
    })


async def _delete_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    root = _root(ctx)
    target = resolve_within(root, str(args.get("path", "")))
    if target == root:
        raise ToolExecutionError("refusing to delete the workspace root")
    if not target.exists():
        raise ToolExecutionError(f"path does not exist: {display_path(root, target)}")
    recursive = bool(args.get("recursive", False))

    def work() -> str:
        if target.is_dir():
            if not recursive:
                try:
                    target.rmdir()
                except OSError as exc:
                    raise ToolExecutionError(
                        "directory is not empty; pass recursive=true to delete it"
                    ) from exc
                return "dir"
            shutil.rmtree(target)
            return "dir"
        target.unlink()
        return "file"

    try:
        kind = await asyncio.to_thread(work)
    except ToolExecutionError:
        raise
    except OSError as exc:
        raise ToolExecutionError(f"could not delete path: {exc}") from exc
    return ToolResult.success({
        "path": display_path(root, target),
        "deleted": kind,
        "recursive": recursive,
    })


async def _make_directory(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    root = _root(ctx)
    target = resolve_within(root, str(args.get("path", "")))
    if target.exists() and not target.is_dir():
        raise ToolExecutionError("path exists and is a file")
    try:
        await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
    except OSError as exc:
        raise ToolExecutionError(f"could not create directory: {exc}") from exc
    return ToolResult.success({"path": display_path(root, target), "created": True})


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="list_files",
        description="List files and folders inside the SAKKATH workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "maxLength": 500,
                         "description": "Relative path (default workspace root)."},
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=_list_files,
        permission=PermissionLevel.READ,
        risk=10,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["files"],
    ))

    registry.register(ToolSpec(
        name="read_file",
        description="Read a UTF-8 text file inside the SAKKATH workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
                "offset": {"type": "integer", "minimum": 0,
                           "description": "Byte offset to start reading from."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        handler=_read_file,
        permission=PermissionLevel.READ,
        risk=15,
        requires_confirmation=False,
        timeout_s=15.0,
        tags=["files"],
    ))

    registry.register(ToolSpec(
        name="write_file",
        description=(
            "Create or overwrite a text file inside the workspace. Always asks "
            "the user for confirmation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
                "content": {"type": "string", "maxLength": 200_000},
                "mode": {"type": "string", "enum": ["overwrite", "append"]},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        handler=_write_file,
        permission=PermissionLevel.DANGEROUS,
        risk=70,
        requires_confirmation=True,
        timeout_s=20.0,
        tags=["files", "destructive"],
    ))

    registry.register(ToolSpec(
        name="delete_file",
        description=(
            "Delete a file or folder inside the workspace. Always asks for "
            "confirmation; folders need recursive=true."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
                "recursive": {"type": "boolean"},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        handler=_delete_file,
        permission=PermissionLevel.DANGEROUS,
        risk=95,
        requires_confirmation=True,
        timeout_s=20.0,
        tags=["files", "destructive"],
    ))

    registry.register(ToolSpec(
        name="make_directory",
        description="Create a folder (including parents) inside the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        handler=_make_directory,
        permission=PermissionLevel.SYSTEM,
        risk=35,
        requires_confirmation=False,
        timeout_s=10.0,
        tags=["files"],
    ))
