"""Structured visual explanations rendered by the HUD.

The LLM never emits HTML. It calls a closed tool whose arguments are
normalized here, then the normalized payload is broadcast on ``ui.visual`` and
rendered with ``textContent`` only by the frontend.
"""

from __future__ import annotations

from .presenter import VisualPresenter
from .tools import register_visual_tools

__all__ = ["VisualPresenter", "register_visual_tools"]
