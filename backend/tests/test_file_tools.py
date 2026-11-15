"""Workspace-confined file tools."""

from __future__ import annotations

import pytest

from sakkath.errors import ToolExecutionError
from sakkath.tools.builtin import files
from sakkath.tools.types import ToolContext


def _ctx(root, settings):
    return ToolContext(
        correlation_id="c", initiated_by="user", settings=settings,
        call_id="call", workspace_root=str(root),
    )


@pytest.fixture
def workspace(tmp_path, settings):
    root = tmp_path / "ws"
    root.mkdir()
    return root, _ctx(root, settings)


async def test_write_list_read_append_and_delete(workspace):
    root, ctx = workspace
    written = await files._write_file(
        {"path": "notes/today.txt", "content": "hello"}, ctx)
    assert written.ok
    assert (root / "notes" / "today.txt").read_text(encoding="utf-8") == "hello"

    appended = await files._write_file(
        {"path": "notes/today.txt", "content": " world", "mode": "append"}, ctx)
    assert appended.ok
    assert (root / "notes" / "today.txt").read_text(encoding="utf-8") == "hello world"

    listed = await files._list_files({"path": "notes"}, ctx)
    assert listed.ok
    assert [entry["name"] for entry in listed.data["entries"]] == ["today.txt"]

    read = await files._read_file({"path": "notes/today.txt"}, ctx)
    assert read.ok
    assert read.data["text"] == "hello world"
    assert read.data["truncated"] is False

    deleted = await files._delete_file({"path": "notes/today.txt"}, ctx)
    assert deleted.ok and deleted.data["deleted"] == "file"
    assert not (root / "notes" / "today.txt").exists()


async def test_make_and_recursive_delete_directory(workspace):
    root, ctx = workspace
    made = await files._make_directory({"path": "a/b/c"}, ctx)
    assert made.ok
    (root / "a" / "b" / "c" / "file.txt").write_text("x", encoding="utf-8")

    with pytest.raises(ToolExecutionError):
        await files._delete_file({"path": "a"}, ctx)

    removed = await files._delete_file({"path": "a", "recursive": True}, ctx)
    assert removed.ok and removed.data["deleted"] == "dir"
    assert not (root / "a").exists()


async def test_paths_cannot_escape_the_workspace(workspace, tmp_path):
    root, ctx = workspace
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(ToolExecutionError):
        await files._read_file({"path": "../outside.txt"}, ctx)
    with pytest.raises(ToolExecutionError):
        await files._write_file({"path": str(outside), "content": "x"}, ctx)
    with pytest.raises(ToolExecutionError):
        await files._list_files({"path": ".."}, ctx)
    with pytest.raises(ToolExecutionError):
        await files._delete_file({"path": "."}, ctx)


async def test_binary_files_are_not_returned_as_text(workspace):
    root, ctx = workspace
    (root / "blob.bin").write_bytes(b"\x00\x01\x02")
    with pytest.raises(ToolExecutionError):
        await files._read_file({"path": "blob.bin"}, ctx)


async def test_write_rejects_oversized_content(workspace, settings):
    root, ctx = workspace
    settings.tools.max_write_bytes = 8
    with pytest.raises(ToolExecutionError):
        await files._write_file({"path": "big.txt", "content": "x" * 9}, ctx)
