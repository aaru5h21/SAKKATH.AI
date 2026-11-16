"""Cross-platform desktop overlay: companion, area selection and annotations.

A single Tk thread owns every window so no Tk object is touched from the event
loop. Commands arrive through a queue and results are returned with futures.
"""

from __future__ import annotations

import ctypes
import math
import queue
import re
import sys
import threading
import time
from concurrent.futures import Future
from typing import Any

from sakkath.desktop import capture
from sakkath.logging_setup import get_logger
from sakkath.system import desktop

log = get_logger("desktop.overlay")

_TRANSPARENT = "#010203"
_ACCENT = "#4de3ff"
_ACCENT_SOFT = "#1b6f82"
_TEXT = "#eafcff"
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_CHARACTERS = {"orb", "reticle", "hex"}
_SIZES = {"small": 64, "medium": 92, "large": 132}
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000


def _click_through(window: Any) -> None:
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winfo_id())
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd, _GWL_EXSTYLE,
            style | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW
            | _WS_EX_LAYERED | _WS_EX_NOACTIVATE,
        )
        capture.exclude_hwnd(hwnd, True)
    except Exception:
        log.debug("could not make overlay click-through", exc_info=True)


def _hwnd_apply_capture(window: Any) -> None:
    try:
        capture.exclude_hwnd(int(window.winfo_id()), True)
    except Exception:
        pass


class DesktopOverlay:
    def __init__(self) -> None:
        self.available = False
        self.unavailable_reason: str | None = None
        self._queue: queue.Queue[tuple[str, dict[str, Any], Future[Any]]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._root: Any = None
        self._selector: Any = None
        self._selector_future: Future[Any] | None = None
        self._selector_start: tuple[int, int] | None = None
        self._selector_points: list[tuple[int, int]] = []
        self._selector_canvas: Any = None
        self._selector_timeout: Any = None
        self._prompt: Any = None
        self._prompt_future: Future[Any] | None = None
        self._prompt_timeout: Any = None
        self._annotations: Any = None
        self._annotation_canvas: Any = None
        self._annotation_clear: Any = None
        self._companion: Any = None
        self._companion_canvas: Any = None
        self._companion_enabled = False
        self._companion_character = "orb"
        self._companion_size = 92
        self._companion_offset = 28
        self._companion_tick_scheduled = False
        self._phase = 0.0
        self._origin = (0, 0, 0, 0)

    # ------------------------------------------------------------------ life
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="desktop-overlay",
                                        daemon=True)
        self._thread.start()
        self._ready.wait(timeout=6.0)
        if not self.available:
            log.warning("desktop overlay unavailable",
                        extra={"reason": self.unavailable_reason})

    def stop(self) -> None:
        if self._thread is None:
            return
        self._post("quit", {})
        self._thread.join(timeout=2.0)
        self._thread = None
        self.available = False

    def _run(self) -> None:
        try:
            import tkinter as tk
        except Exception as exc:
            self.unavailable_reason = f"tkinter unavailable: {exc}"
            self._ready.set()
            return
        try:
            desktop.ensure_dpi_awareness()
            root = tk.Tk()
            root.withdraw()
            root.title("SAKKATH overlay")
            root.after(20, self._pump)
            self._root = root
            self._origin = desktop.virtual_screen()
            self.available = True
            self._ready.set()
            root.mainloop()
        except Exception as exc:
            self.unavailable_reason = f"{type(exc).__name__}: {exc}"
            self.available = False
            self._ready.set()
            log.warning("overlay thread failed", exc_info=True)

    def _post(self, action: str, payload: dict[str, Any]) -> Future[Any]:
        future: Future[Any] = Future()
        if not self.available:
            if action in {"select", "prompt"}:
                future.set_result(None)
            else:
                future.set_result(False)
            return future
        self._queue.put((action, payload, future))
        return future

    def _pump(self) -> None:
        while True:
            try:
                action, payload, future = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                if action == "select":
                    self._begin_select(payload, future)
                elif action == "prompt":
                    self._begin_prompt(payload, future)
                elif action == "companion":
                    future.set_result(self._configure_companion(payload))
                elif action == "annotate":
                    future.set_result(self._show_annotations(payload))
                elif action == "clear":
                    self._clear_annotations()
                    future.set_result(True)
                elif action == "quit":
                    self._close_all()
                    future.set_result(True)
                    if self._root is not None:
                        self._root.quit()
                    return
                else:
                    future.set_result(None)
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
        if self._root is not None:
            self._root.after(20, self._pump)

    def _close_all(self) -> None:
        if self._prompt_future is not None:
            self._finish_prompt(None)
        for attr in ("_selector", "_annotations", "_companion"):
            window = getattr(self, attr, None)
            if window is not None:
                try:
                    window.destroy()
                except Exception:
                    pass
                setattr(self, attr, None)

    # --------------------------------------------------------------- companion
    def configure_companion(self, *, enabled: bool = False, character: str = "orb",
                            size: str = "medium", offset_px: int = 28) -> bool:
        return bool(self._post("companion", {
            "enabled": bool(enabled), "character": str(character),
            "size": str(size), "offset_px": int(offset_px),
        }).result(timeout=3.0))

    def _configure_companion(self, payload: dict[str, Any]) -> bool:
        self._companion_enabled = bool(payload.get("enabled"))
        character = str(payload.get("character", "orb")).lower()
        self._companion_character = character if character in _CHARACTERS else "orb"
        size = str(payload.get("size", "medium")).lower()
        self._companion_size = _SIZES.get(size, _SIZES["medium"])
        self._companion_offset = max(0, min(int(payload.get("offset_px", 28)), 160))
        if self._companion_enabled:
            if self._companion is None:
                self._create_companion()
            if not self._companion_tick_scheduled:
                self._companion_tick_scheduled = True
                self._tick_companion()
        elif self._companion is not None:
            try:
                self._companion.destroy()
            except Exception:
                pass
            self._companion = None
            self._companion_canvas = None
            self._companion_tick_scheduled = False
        return True

    def _create_companion(self) -> None:
        import tkinter as tk
        if self._root is None:
            return
        diameter = self._companion_size
        pad = 32
        window = tk.Toplevel(self._root)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.configure(bg=_TRANSPARENT)
        if sys.platform == "win32":
            window.attributes("-transparentcolor", _TRANSPARENT)
        window.geometry(f"{diameter + pad}x{diameter + pad}+0+0")
        canvas = tk.Canvas(window, bg=_TRANSPARENT, highlightthickness=0,
                           bd=0, width=diameter + pad, height=diameter + pad)
        canvas.pack(fill="both", expand=True)
        window.update_idletasks()
        _click_through(window)
        self._companion = window
        self._companion_canvas = canvas

    def _tick_companion(self) -> None:
        if not self._companion_enabled or self._companion is None:
            self._companion_tick_scheduled = False
            return
        try:
            px, py = desktop.position()
        except Exception:
            try:
                px, py = self._root.winfo_pointerxy()
            except Exception:
                return
        size = self._companion_size
        pad = 32
        total = size + pad
        x = px + self._companion_offset
        y = py + self._companion_offset
        ox, oy, vw, vh = self._origin
        if x + total > ox + vw:
            x = px - total - self._companion_offset
        if y + total > oy + vh:
            y = py - total - self._companion_offset
        x = max(ox, min(x, ox + max(0, vw - total)))
        y = max(oy, min(y, oy + max(0, vh - total)))
        try:
            self._companion.geometry(f"{total}x{total}+{x}+{y}")
            self._draw_companion()
        except Exception:
            self._companion_tick_scheduled = False
            return
        if self._root is not None:
            self._root.after(33, self._tick_companion)
        else:
            self._companion_tick_scheduled = False

    def _draw_companion(self) -> None:
        canvas = self._companion_canvas
        if canvas is None:
            return
        canvas.delete("all")
        self._phase = (self._phase + 0.12) % (math.pi * 2)
        size = self._companion_size
        pad = 32
        cx = (size + pad) / 2
        cy = (size + pad) / 2
        r = size * 0.34
        pulse = 1.0 + 0.05 * math.sin(self._phase)
        if self._companion_character == "orb":
            canvas.create_oval(cx - r * 1.65, cy - r * 1.65, cx + r * 1.65, cy + r * 1.65,
                               outline=_ACCENT_SOFT, width=1)
            canvas.create_oval(cx - r * pulse, cy - r * pulse,
                               cx + r * pulse, cy + r * pulse,
                               outline=_ACCENT, width=max(2, size // 34))
            canvas.create_oval(cx - r * 0.55, cy - r * 0.55,
                               cx + r * 0.55, cy + r * 0.55,
                               fill=_ACCENT_SOFT, outline="")
            for index in range(3):
                start = math.degrees(self._phase + index * 2.094)
                canvas.create_arc(cx - r * 1.35, cy - r * 1.35,
                                  cx + r * 1.35, cy + r * 1.35,
                                  start=start, extent=58, style="arc",
                                  outline=_ACCENT, width=2)
            canvas.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=_TEXT, outline="")
        elif self._companion_character == "reticle":
            spike = r * 1.6
            for angle in (0, 90, 180, 270):
                radians = math.radians(angle + 8)
                canvas.create_line(cx + math.cos(radians) * r * 1.15,
                                   cy + math.sin(radians) * r * 1.15,
                                   cx + math.cos(radians) * spike,
                                   cy + math.sin(radians) * spike,
                                   fill=_ACCENT, width=2)
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=_ACCENT, width=2)
            for index in range(4):
                start = math.degrees(self._phase + index * 1.571)
                canvas.create_arc(cx - r * 0.65, cy - r * 0.65,
                                  cx + r * 0.65, cy + r * 0.65,
                                  start=start, extent=54, style="arc",
                                  outline=_TEXT, width=2)
            canvas.create_line(cx - 5, cy, cx + 5, cy, fill=_TEXT, width=2)
            canvas.create_line(cx, cy - 5, cx, cy + 5, fill=_TEXT, width=2)
        else:
            points: list[float] = []
            for index in range(6):
                angle = math.radians(60 * index - 30 + math.degrees(self._phase) * 0.25)
                points.extend([cx + math.cos(angle) * r * 1.25,
                               cy + math.sin(angle) * r * 1.25])
            canvas.create_polygon(points, outline=_ACCENT, fill="", width=2)
            inner: list[float] = []
            for index in range(6):
                angle = math.radians(60 * index - 30 - math.degrees(self._phase) * 0.4)
                inner.extend([cx + math.cos(angle) * r * 0.55,
                              cy + math.sin(angle) * r * 0.55])
            canvas.create_polygon(inner, outline=_ACCENT_SOFT, fill="", width=1)
            canvas.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=_TEXT, outline="")

    # -------------------------------------------------------------- quick ask
    def ask_prompt(self, label: str = "ASK SAKKATH",
                   timeout_s: float = 60.0) -> str | None:
        if not self.available:
            return None
        future = self._post("prompt", {"label": label,
                                       "timeout_s": timeout_s})
        try:
            return future.result(timeout=max(5.0, timeout_s + 5.0))
        except Exception:
            return None

    def _begin_prompt(self, payload: dict[str, Any], future: Future[Any]) -> None:
        import tkinter as tk
        if self._prompt is not None:
            future.set_result(None)
            return
        label = str(payload.get("label", "ASK SAKKATH")).strip().upper()[:40]
        timeout_s = max(5.0, min(float(payload.get("timeout_s", 60.0)), 180.0))
        width, height = 480, 74
        cursor_x = int(self._root.winfo_pointerx())
        cursor_y = int(self._root.winfo_pointery())
        ox, oy, vw, vh = self._origin
        x = min(max(ox + 8, cursor_x - 48), ox + vw - width - 8)
        y = cursor_y + 22
        if y + height > oy + vh - 8:
            y = cursor_y - height - 22
        y = max(oy + 8, y)

        window = tk.Toplevel(self._root)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.configure(bg=_ACCENT)
        window.geometry(f"{width}x{height}+{x}+{y}")
        frame = tk.Frame(window, bg="#030c14", padx=12, pady=9)
        frame.pack(fill="both", expand=True, padx=1, pady=1)
        hint = f"{label}  ·  ENTER to send  ·  ESC to cancel"
        tk.Label(frame, text=hint, bg="#030c14", fg=_ACCENT_SOFT,
                 font=("Consolas", 8), anchor="w").pack(fill="x")
        entry = tk.Entry(frame, bg="#061820", fg=_TEXT, insertbackground=_ACCENT,
                         relief="flat", font=("Consolas", 12), bd=0)
        entry.pack(fill="x", ipady=6, pady=(5, 0))

        def on_submit(_event: Any = None) -> None:
            text = entry.get().strip()
            self._finish_prompt(text or None)

        def on_cancel(_event: Any = None) -> None:
            self._finish_prompt(None)

        entry.bind("<Return>", on_submit)
        entry.bind("<KP_Enter>", on_submit)
        window.bind("<Escape>", on_cancel)
        self._prompt = window
        self._prompt_future = future
        self._prompt_timeout = self._root.after(
            int(timeout_s * 1000), lambda: self._finish_prompt(None))
        window.lift()
        window.focus_force()
        entry.focus_set()
        entry.icursor("end")

    def _finish_prompt(self, result: str | None) -> None:
        future = self._prompt_future
        self._prompt_future = None
        if self._prompt_timeout is not None:
            try:
                self._root.after_cancel(self._prompt_timeout)
            except Exception:
                pass
            self._prompt_timeout = None
        if self._prompt is not None:
            try:
                self._prompt.destroy()
            except Exception:
                pass
            self._prompt = None
        if future is not None and not future.done():
            future.set_result(result)

    # ----------------------------------------------------------------- selector
    def select_region(self, mode: str = "rectangle", timeout_s: float = 45.0) -> dict[str, Any] | None:
        if not self.available:
            return None
        future = self._post("select", {"mode": mode, "timeout_s": timeout_s})
        try:
            return future.result(timeout=max(5.0, timeout_s + 5.0))
        except Exception:
            return None

    def _begin_select(self, payload: dict[str, Any], future: Future[Any]) -> None:
        import tkinter as tk
        if self._selector is not None:
            future.set_result(None)
            return
        mode = str(payload.get("mode", "rectangle")).lower()
        timeout_s = max(5.0, min(float(payload.get("timeout_s", 45.0)), 180.0))
        ox, oy, vw, vh = self._origin
        window = tk.Toplevel(self._root)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.configure(bg="#000000")
        window.attributes("-alpha", 0.30)
        window.geometry(f"{vw}x{vh}+{ox}+{oy}")
        canvas = tk.Canvas(window, bg="#000000", highlightthickness=0, bd=0,
                           cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        hint = f"Drag to select  |  {'freehand' if mode == 'freehand' else 'rectangle'}  |  Esc to cancel"
        canvas.create_text(24, 24, text=hint, anchor="nw", fill=_TEXT,
                           font=("Segoe UI", 12, "bold"))
        window.focus_force()
        self._selector = window
        self._selector_canvas = canvas
        self._selector_future = future
        self._selector_start = None
        self._selector_points = []
        self._selector_timeout = self._root.after(
            int(timeout_s * 1000), lambda: self._finish_select(None))

        def local(event: Any) -> tuple[int, int]:
            return int(event.x), int(event.y)

        def on_press(event: Any) -> None:
            self._selector_start = local(event)
            self._selector_points = [local(event)]
            canvas.delete("selection")
            if mode == "freehand":
                self._selector_points = [local(event)]

        def on_move(event: Any) -> None:
            if self._selector_start is None:
                return
            x0, y0 = self._selector_start
            x1, y1 = local(event)
            canvas.delete("selection")
            if mode == "freehand":
                self._selector_points.append((x1, y1))
                if len(self._selector_points) > 1:
                    flat = [value for point in self._selector_points for value in point]
                    canvas.create_line(*flat, fill=_ACCENT, width=3, tags="selection")
                if x1 > x0:
                    outline = (x0, y0, x1, y1)
                    canvas.create_rectangle(*outline, outline=_ACCENT_SOFT,
                                            width=1, dash=(4, 4), tags="selection")
                return
            canvas.create_rectangle(x0, y0, x1, y1, outline=_ACCENT, width=2,
                                    tags="selection")
            canvas.create_rectangle(x0, y0, x1, y1, outline=_ACCENT_SOFT, width=1,
                                    dash=(4, 4), tags="selection")

        def on_release(event: Any) -> None:
            if self._selector_start is None:
                return
            x0, y0 = self._selector_start
            x1, y1 = local(event)
            if mode == "freehand" and self._selector_points:
                xs = [point[0] for point in self._selector_points]
                ys = [point[1] for point in self._selector_points]
                x0, x1 = min(xs), max(xs)
                y0, y1 = min(ys), max(ys)
            left, top = min(x0, x1), min(y0, y1)
            width, height = abs(x1 - x0), abs(y1 - y0)
            if width < 8 or height < 8:
                self._finish_select(None)
                return
            self._finish_select({
                "x": left + ox, "y": top + oy,
                "width": width, "height": height,
                "mode": mode,
            })

        def on_cancel(_event: Any = None) -> None:
            self._finish_select(None)

        canvas.bind("<ButtonPress-1>", on_press)
        canvas.bind("<B1-Motion>", on_move)
        canvas.bind("<ButtonRelease-1>", on_release)
        window.bind("<Escape>", on_cancel)
        _hwnd_apply_capture(window)

    def _finish_select(self, result: dict[str, Any] | None) -> None:
        future = self._selector_future
        self._selector_future = None
        if self._selector_timeout is not None:
            try:
                self._root.after_cancel(self._selector_timeout)
            except Exception:
                pass
            self._selector_timeout = None
        if self._selector is not None:
            try:
                self._selector.destroy()
            except Exception:
                pass
            self._selector = None
            self._selector_canvas = None
        self._selector_start = None
        self._selector_points = []
        if future is not None and not future.done():
            future.set_result(result)

    # -------------------------------------------------------------- annotations
    def annotate(self, shapes: list[dict[str, Any]], ttl_s: float = 8.0) -> bool:
        return bool(self._post("annotate", {"shapes": shapes,
                                           "ttl_s": float(ttl_s)}).result(timeout=3.0))

    def highlight(self, rect: dict[str, Any], label: str = "",
                  ttl_s: float = 8.0) -> bool:
        shapes: list[dict[str, Any]] = [{"type": "rect", **rect}]
        if label:
            shapes.append({
                "type": "label",
                "x": int(rect.get("x", 0)) + int(rect.get("width", 0)) // 2,
                "y": max(0, int(rect.get("y", 0)) - 12),
                "text": label,
            })
        return self.annotate(shapes, ttl_s=ttl_s)

    def clear(self) -> bool:
        return bool(self._post("clear", {}).result(timeout=3.0))

    def _show_annotations(self, payload: dict[str, Any]) -> bool:
        import tkinter as tk
        shapes = payload.get("shapes") or []
        if not isinstance(shapes, list):
            return False
        shapes = [shape for shape in shapes[:64] if isinstance(shape, dict)]
        ttl_s = max(0.5, min(float(payload.get("ttl_s", 8.0)), 120.0))
        ox, oy, vw, vh = self._origin
        if self._annotations is None:
            window = tk.Toplevel(self._root)
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            window.configure(bg=_TRANSPARENT)
            if sys.platform == "win32":
                window.attributes("-transparentcolor", _TRANSPARENT)
            window.geometry(f"{vw}x{vh}+{ox}+{oy}")
            canvas = tk.Canvas(window, bg=_TRANSPARENT, highlightthickness=0, bd=0)
            canvas.pack(fill="both", expand=True)
            window.update_idletasks()
            _click_through(window)
            self._annotations = window
            self._annotation_canvas = canvas
        canvas = self._annotation_canvas
        canvas.delete("all")
        for shape in shapes:
            try:
                self._draw_shape(canvas, shape, ox, oy)
            except Exception:
                continue
        if self._annotation_clear is not None:
            try:
                self._root.after_cancel(self._annotation_clear)
            except Exception:
                pass
        self._annotation_clear = self._root.after(
            int(ttl_s * 1000), self._clear_annotations)
        return True

    def _draw_shape(self, canvas: Any, shape: dict[str, Any], ox: int, oy: int) -> None:
        kind = str(shape.get("type", "")).lower()
        color = str(shape.get("color", _ACCENT))
        if not _COLOR_RE.match(color):
            color = _ACCENT
        width = max(1, min(int(shape.get("stroke", 3)), 12))
        x = float(shape.get("x", 0)) - ox
        y = float(shape.get("y", 0)) - oy
        w = float(shape.get("width", 0))
        h = float(shape.get("height", 0))
        if kind == "rect":
            canvas.create_rectangle(x, y, x + w, y + h, outline=color, width=width)
        elif kind == "circle":
            canvas.create_oval(x, y, x + w, y + h, outline=color, width=width)
        elif kind in {"line", "arrow"}:
            x2 = float(shape.get("x2", x)) - ox
            y2 = float(shape.get("y2", y)) - oy
            canvas.create_line(x, y, x2, y2, fill=color, width=width,
                               arrow="last" if kind == "arrow" else "none",
                               arrowshape=(12, 15, 4))
        elif kind == "label":
            text = str(shape.get("text", ""))[:240]
            if not text:
                return
            anchor = str(shape.get("anchor", "s"))
            if anchor not in {"n", "s", "e", "w", "nw", "ne", "sw", "se", "center"}:
                anchor = "s"
            canvas.create_text(x + 1, y + 1, text=text, fill="#001014", anchor=anchor,
                               font=("Segoe UI", 11, "bold"), justify="center")
            canvas.create_text(x, y, text=text, fill=_TEXT, anchor=anchor,
                               font=("Segoe UI", 11, "bold"), justify="center")
        elif kind == "bubble":
            text = str(shape.get("text", ""))[:240]
            if not text:
                return
            canvas.create_rectangle(x, y, x + max(120, w), y + max(32, h),
                                    fill="#03151b", outline=color, width=2)
            canvas.create_text(x + 12, y + 12, text=text, fill=_TEXT, anchor="nw",
                               width=max(80, int(max(120, w)) - 24),
                               font=("Segoe UI", 11))

    def _clear_annotations(self) -> None:
        if self._annotation_clear is not None:
            try:
                self._root.after_cancel(self._annotation_clear)
            except Exception:
                pass
            self._annotation_clear = None
        if self._annotation_canvas is not None:
            try:
                self._annotation_canvas.delete("all")
            except Exception:
                pass
        if self._annotations is not None:
            try:
                self._annotations.destroy()
            except Exception:
                pass
            self._annotations = None
            self._annotation_canvas = None
