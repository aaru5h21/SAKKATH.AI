"""Screen OCR with graceful provider fallback.

Engines, in order of preference for ``auto`` on Windows:

1. **WinRT** — the OCR engine built into Windows 10/11, driven by a small
   bundled PowerShell script. No pip package and no network access.
2. **pytesseract** — if the user installed ``pytesseract`` + Tesseract.
3. **winocr** — if the user installed the ``winocr`` wheel.

If none is available the caller gets :class:`NotConfiguredError` with an
actionable message instead of fake success. All returned boxes are in *image*
pixel coordinates.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sakkath.errors import NotConfiguredError
from sakkath.logging_setup import get_logger

log = get_logger("vision.ocr")

IS_WINDOWS = sys.platform == "win32"
_SCRIPT = Path(__file__).with_name("win_ocr.ps1")


class OcrUnavailable(Exception):
    """Internal: one engine failed, try the next."""


@dataclass(slots=True)
class OcrWord:
    text: str
    x: float
    y: float
    width: float
    height: float
    confidence: float | None = None

    @property
    def center(self) -> tuple[int, int]:
        return int(round(self.x + self.width / 2)), int(round(self.y + self.height / 2))

    def to_dict(self) -> dict[str, Any]:
        cx, cy = self.center
        return {
            "text": self.text,
            "x": round(self.x, 1), "y": round(self.y, 1),
            "width": round(self.width, 1), "height": round(self.height, 1),
            "center": [cx, cy],
            "confidence": self.confidence,
        }


@dataclass(slots=True)
class OcrLine:
    text: str
    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[int, int]:
        return int(round(self.x + self.width / 2)), int(round(self.y + self.height / 2))

    def to_dict(self) -> dict[str, Any]:
        cx, cy = self.center
        return {
            "text": self.text,
            "x": round(self.x, 1), "y": round(self.y, 1),
            "width": round(self.width, 1), "height": round(self.height, 1),
            "center": [cx, cy],
        }


@dataclass(slots=True)
class OcrResult:
    text: str
    lines: list[OcrLine]
    words: list[OcrWord]
    engine: str
    width: int
    height: int
    language: str | None = None

    def find(self, query: str, *, case_sensitive: bool = False) -> list[dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        needle = query if case_sensitive else query.lower()

        def matches(haystack: str) -> bool:
            return needle in (haystack if case_sensitive else haystack.lower())

        hits = [line.to_dict() | {"kind": "line"}
                for line in self.lines if matches(line.text)]
        if hits:
            return hits
        return [word.to_dict() | {"kind": "word"}
                for word in self.words if matches(word.text)]


def _box_from_mapping(value: Any) -> tuple[float, float, float, float]:
    if value is None:
        return 0.0, 0.0, 0.0, 0.0
    get = (lambda name: value.get(name)) if isinstance(value, dict) else (
        lambda name: getattr(value, name, 0))
    return (float(get("x") or 0), float(get("y") or 0),
            float(get("width") or get("w") or 0),
            float(get("height") or get("h") or 0))


def _result_from_lines(engine: str, lines: list[OcrLine], words: list[OcrWord],
                       size: tuple[int, int], language: str | None) -> OcrResult:
    text = "\n".join(line.text for line in lines if line.text)
    if not text:
        text = " ".join(word.text for word in words)
    return OcrResult(
        text=text, lines=lines, words=words, engine=engine,
        width=int(size[0]), height=int(size[1]), language=language)


# --------------------------------------------------------------------- WinRT
async def _winrt(image, language: str, timeout_s: float) -> OcrResult:
    if not IS_WINDOWS:
        raise OcrUnavailable("WinRT OCR is Windows-only")
    if not _SCRIPT.is_file():
        raise OcrUnavailable("bundled WinRT OCR script is missing")

    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        raise OcrUnavailable("powershell not found")

    handle, path = tempfile.mkstemp(prefix="sakkath_ocr_", suffix=".png")
    os.close(handle)
    try:
        await asyncio.to_thread(image.save, path, "PNG")
        args = [
            powershell, "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT), "-Path", path,
        ]
        if language:
            args.extend(["-Language", language])
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=max(2.0, timeout_s))
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise OcrUnavailable("WinRT OCR timed out") from exc
        if proc.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise OcrUnavailable(detail[-500:] or "WinRT OCR failed")
        payload = json.loads(stdout.decode("utf-8", errors="replace") or "{}",
                             strict=False)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    lines: list[OcrLine] = []
    words: list[OcrWord] = []
    for line in payload.get("lines") or []:
        line_words: list[OcrWord] = []
        for word in line.get("words") or []:
            text = str(word.get("text", ""))
            if not text:
                continue
            item = OcrWord(
                text=text,
                x=float(word.get("x", 0)), y=float(word.get("y", 0)),
                width=float(word.get("w", word.get("width", 0))),
                height=float(word.get("h", word.get("height", 0))),
            )
            line_words.append(item)
            words.append(item)
        if not line_words:
            continue
        left = min(word.x for word in line_words)
        top = min(word.y for word in line_words)
        right = max(word.x + word.width for word in line_words)
        bottom = max(word.y + word.height for word in line_words)
        lines.append(OcrLine(
            text=str(line.get("text", "")).strip(),
            x=left, y=top, width=right - left, height=bottom - top,
        ))

    return _result_from_lines(
        "winrt", lines, words, image.size, payload.get("language"))


# ---------------------------------------------------------------- pytesseract
def _pytesseract(image, language: str) -> OcrResult:
    try:
        import pytesseract
        from pytesseract import Output
    except ImportError as exc:
        raise OcrUnavailable("pytesseract is not installed") from exc
    if not shutil.which("tesseract"):
        raise OcrUnavailable("the tesseract executable is not on PATH")

    kwargs: dict[str, Any] = {"output_type": Output.DICT}
    if language:
        kwargs["lang"] = language
    try:
        data = pytesseract.image_to_data(image, **kwargs)
    except Exception as exc:  # noqa: BLE001 - provider specific
        raise OcrUnavailable(f"pytesseract failed: {exc}") from exc

    words: list[OcrWord] = []
    grouped: dict[tuple[int, int, int], list[OcrWord]] = {}
    for index, raw_text in enumerate(data.get("text", [])):
        text = str(raw_text).strip()
        if not text:
            continue
        try:
            confidence = float(data["conf"][index])
        except (KeyError, IndexError, TypeError, ValueError):
            confidence = None
        item = OcrWord(
            text=text,
            x=float(data["left"][index]), y=float(data["top"][index]),
            width=float(data["width"][index]),
            height=float(data["height"][index]),
            confidence=confidence,
        )
        words.append(item)
        key = (
            int(data["block_num"][index]),
            int(data["par_num"][index]),
            int(data["line_num"][index]),
        )
        grouped.setdefault(key, []).append(item)

    lines: list[OcrLine] = []
    for items in grouped.values():
        left = min(item.x for item in items)
        top = min(item.y for item in items)
        right = max(item.x + item.width for item in items)
        bottom = max(item.y + item.height for item in items)
        lines.append(OcrLine(
            text=" ".join(item.text for item in items),
            x=left, y=top, width=right - left, height=bottom - top,
        ))
    return _result_from_lines("pytesseract", lines, words, image.size, language)


# --------------------------------------------------------------------- winocr
async def _winocr(image, language: str) -> OcrResult:
    try:
        import winocr
    except ImportError as exc:
        raise OcrUnavailable("winocr is not installed") from exc

    lang = language or "en"
    try:
        if hasattr(winocr, "recognize_pil"):
            outcome = winocr.recognize_pil(image, lang)
            if inspect.isawaitable(outcome):
                outcome = await outcome
        elif hasattr(winocr, "recognize_pil_sync"):
            outcome = await asyncio.to_thread(winocr.recognize_pil_sync, image, lang)
        else:
            raise OcrUnavailable("installed winocr has an unsupported API")
    except OcrUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - provider specific
        raise OcrUnavailable(f"winocr failed: {exc}") from exc

    lines: list[OcrLine] = []
    words: list[OcrWord] = []
    for line in getattr(outcome, "lines", []) or []:
        line_words: list[OcrWord] = []
        for word in getattr(line, "words", []) or []:
            text = str(getattr(word, "text", "")).strip()
            if not text:
                continue
            rect = getattr(word, "bounding_rect", None)
            x, y, width, height = _box_from_mapping(rect)
            item = OcrWord(text=text, x=x, y=y, width=width, height=height)
            line_words.append(item)
            words.append(item)
        if line_words:
            left = min(item.x for item in line_words)
            top = min(item.y for item in line_words)
            right = max(item.x + item.width for item in line_words)
            bottom = max(item.y + item.height for item in line_words)
            lines.append(OcrLine(
                text=str(getattr(line, "text", "")).strip(),
                x=left, y=top, width=right - left, height=bottom - top,
            ))
    return _result_from_lines("winocr", lines, words, image.size, language or None)


# ----------------------------------------------------------------- public API
async def recognize(image, *, engine: str = "auto", language: str = "",
                    timeout_s: float = 20.0) -> OcrResult:
    """OCR a Pillow image; fall back across providers when ``engine='auto'``."""
    engine = (engine or "auto").lower()
    if engine == "none":
        raise NotConfiguredError("screen OCR is disabled (vision.ocr_engine='none')")

    if engine == "auto":
        candidates = (["winrt"] if IS_WINDOWS else []) + ["pytesseract", "winocr"]
    elif engine == "winrt":
        candidates = ["winrt"]
    elif engine in ("pytesseract", "tesseract"):
        candidates = ["pytesseract"]
    elif engine == "winocr":
        candidates = ["winocr"]
    else:
        raise ValueError(f"unknown OCR engine: {engine!r}")

    failures: list[str] = []
    for candidate in candidates:
        try:
            if candidate == "winrt":
                return await _winrt(image, language, timeout_s)
            if candidate == "pytesseract":
                return await asyncio.to_thread(_pytesseract, image, language)
            return await _winocr(image, language)
        except OcrUnavailable as exc:
            failures.append(f"{candidate}: {exc}")
        except Exception as exc:  # noqa: BLE001 - never leak a provider crash
            log.warning("OCR engine crashed", extra={
                "engine": candidate, "error": str(exc)})
            failures.append(f"{candidate}: {exc}")

    detail = "; ".join(failures) or "no OCR engine available"
    raise NotConfiguredError(
        "screen OCR is unavailable. On Windows 10/11 the built-in engine should "
        f"work; otherwise install Tesseract + pytesseract. Details: {detail}")
