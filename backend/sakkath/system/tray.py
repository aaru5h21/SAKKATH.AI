"""Optional system-tray icon (requires pystray + Pillow)."""

from __future__ import annotations

import threading
from typing import Any

from sakkath.events.bus import EventBus
from sakkath.events.types import Topics
from sakkath.logging_setup import get_logger

log = get_logger("system.tray")


class TrayIcon:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self.available = False
        self.unavailable_reason: str | None = None
        self._icon: Any = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        try:
            import pystray
            from PIL import Image, ImageDraw
        except Exception as exc:
            self.unavailable_reason = f"pystray/Pillow unavailable: {exc}"
            return
        image = Image.new("RGBA", (64, 64), (2, 10, 14, 255))
        draw = ImageDraw.Draw(image)
        draw.ellipse((8, 8, 56, 56), outline=(77, 227, 255, 255), width=4)
        draw.ellipse((24, 24, 40, 40), fill=(77, 227, 255, 255))
        draw.line((32, 2, 32, 14), fill=(234, 252, 255, 255), width=3)
        draw.line((32, 50, 32, 62), fill=(234, 252, 255, 255), width=3)
        menu = pystray.Menu(
            pystray.MenuItem("Show Sakkath", lambda: self._show(), default=True),
            pystray.MenuItem("Quick ask", lambda: self._quick_ask()),
            pystray.MenuItem("Ask about screen area", lambda: self._area()),
            pystray.MenuItem("Toggle companion", lambda: self._companion()),
            pystray.MenuItem("Stop speaking", lambda: self._stop()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: self._quit()),
        )
        self._icon = pystray.Icon("sakkath", image, "SAKKATH", menu)
        self._thread = threading.Thread(target=self._run, name="sakkath-tray",
                                        daemon=True)
        self.available = True
        self._thread.start()

    def _run(self) -> None:
        try:
            self._icon.run()
        except Exception:
            log.warning("tray icon stopped unexpectedly", exc_info=True)

    def _show(self) -> None:
        self.bus.publish_soon(Topics.UI_TOGGLE_VISIBLE, {"force": "show"},
                              source="tray")

    def _area(self) -> None:
        self.bus.publish_soon(Topics.SCREEN_ASK_AREA, {"source": "tray"},
                              source="tray")

    def _quick_ask(self) -> None:
        self.bus.publish_soon(Topics.UI_QUICK_ASK, {"source": "tray"},
                              source="tray")

    def _companion(self) -> None:
        self.bus.publish_soon(Topics.UI_COMPANION, {"action": "toggle"},
                              source="tray")

    def _stop(self) -> None:
        self.bus.publish_soon(Topics.ASSISTANT_STOP, {"source": "tray"},
                              source="tray")

    def _quit(self) -> None:
        self.bus.publish_soon(Topics.SYSTEM_SHUTDOWN, {"reason": "tray"},
                              source="tray")

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.available = False
