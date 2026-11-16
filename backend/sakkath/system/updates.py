"""Git-based update checks and fast-forward pulls."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from sakkath.logging_setup import get_logger

log = get_logger("system.updates")

REPO_ROOT = Path(__file__).resolve().parents[3]
_GIT = shutil.which("git")


def available() -> bool:
    return bool(_GIT) and (REPO_ROOT / ".git").is_dir()


def _git(*args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    if not _GIT:
        raise RuntimeError("git is not installed")
    return subprocess.run(
        [_GIT, "-C", str(REPO_ROOT), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def check(fetch: bool = True) -> dict[str, Any]:
    if not available():
        return {"ok": False, "error": "not a git checkout", "available": False}
    try:
        branch = _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        if fetch:
            fetched = _git("fetch", "--quiet", timeout=45.0)
            if fetched.returncode != 0:
                return {
                    "ok": False, "available": True, "branch": branch,
                    "error": (fetched.stderr or fetched.stdout).strip()[:300],
                }
        counts = _git("rev-list", "--left-right", "--count", "@{u}...HEAD")
        if counts.returncode != 0:
            return {
                "ok": False, "available": True, "branch": branch,
                "error": "no upstream branch configured",
            }
        parts = counts.stdout.split()
        behind, ahead = (int(parts[0]), int(parts[1])) if len(parts) >= 2 else (0, 0)
        return {
            "ok": True, "available": True, "branch": branch,
            "behind": behind, "ahead": ahead, "update_available": behind > 0,
        }
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
        return {"ok": False, "available": True, "error": str(exc)[:300]}


def apply_update() -> dict[str, Any]:
    if not available():
        return {"ok": False, "error": "not a git checkout"}
    try:
        status = _git("status", "--porcelain")
        if status.returncode != 0:
            return {"ok": False, "error": (status.stderr or "").strip()[:300]}
        if status.stdout.strip():
            return {
                "ok": False,
                "error": "local changes are present; commit or stash them before updating",
            }
        result = _git("pull", "--ff-only", timeout=120.0)
        if result.returncode != 0:
            return {"ok": False, "error": (result.stderr or result.stdout).strip()[:500]}
        return {"ok": True, "output": (result.stdout or "").strip()[:1000],
                "restart_required": True}
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": str(exc)[:300]}
