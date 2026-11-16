"""``python -m sakkath`` — entry point.

Examples::

    python -m sakkath
    python -m sakkath --port 9000 --log-level DEBUG
    python -m sakkath --no-voice --no-vision
    python -m sakkath --print-config
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from sakkath.app import SakkathApp, frontend_available
from sakkath.config import RUNTIME_SETTINGS_PATH, load_settings, redact
from sakkath.errors import ConfigError, SakkathError
from sakkath.logging_setup import configure, get_logger


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="sakkath", description="SAKKATH assistant backend")
    parser.add_argument("--config", help="path to sakkath.yaml")
    parser.add_argument("--host", help="override server.host")
    parser.add_argument("--port", type=int, help="override server.port")
    parser.add_argument("--log-level", help="override logging.level (DEBUG/INFO/...)")
    parser.add_argument("--no-voice", action="store_true", help="start without the voice pipeline")
    parser.add_argument("--no-vision", action="store_true", help="start without hand tracking")
    parser.add_argument("--print-config", action="store_true",
                        help="print the resolved configuration (secrets redacted) and exit")
    parser.add_argument("--list-tools", action="store_true",
                        help="print registered tools and exit")
    return parser.parse_args(argv)


def build_overrides(args: argparse.Namespace) -> dict:
    overrides: dict = {}
    if args.host:
        overrides.setdefault("server", {})["host"] = args.host
    if args.port is not None:
        overrides.setdefault("server", {})["port"] = args.port
    if args.log_level:
        overrides.setdefault("logging", {})["level"] = args.log_level.upper()
    if args.no_voice:
        overrides.setdefault("voice", {})["enabled"] = False
    if args.no_vision:
        overrides.setdefault("vision", {})["enabled"] = False
    return overrides


async def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        settings = load_settings(
            args.config, build_overrides(args), runtime_path=RUNTIME_SETTINGS_PATH)
    except ConfigError as exc:
        print(f"configuration error: {exc.message}", file=sys.stderr)
        if exc.detail:
            print(json.dumps(exc.detail, indent=2, default=str), file=sys.stderr)
        return 2

    if args.print_config:
        print(json.dumps(redact(settings), indent=2, default=str))
        return 0

    configure(settings)
    log = get_logger("main")

    if args.list_tools:
        from sakkath.events.bus import EventBus
        from sakkath.tools import ToolRegistry
        from sakkath.tools.builtin import register_builtin_tools
        from sakkath.visuals import VisualPresenter, register_visual_tools

        registry = ToolRegistry()
        register_builtin_tools(registry, settings)
        register_visual_tools(registry, VisualPresenter(EventBus()))
        print(json.dumps(registry.summary(), indent=2))
        return 0

    if settings.server.serve_frontend and not frontend_available(settings):
        log.warning("frontend not found — API only", extra={"dir": settings.server.frontend_dir})

    app = SakkathApp(settings)
    try:
        await app.start()
    except SakkathError as exc:
        log.error("startup failed", extra={"error": exc.message, "code": exc.code})
        await app.stop()
        return 1

    try:
        await app.wait()
    finally:
        await app.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return asyncio.run(run(argv))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
