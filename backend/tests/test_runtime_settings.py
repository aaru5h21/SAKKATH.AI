"""Runtime settings overlay and app-level settings validation."""

import json

import pytest

import sakkath.app as app_module
from sakkath.app import SakkathApp
from sakkath.config import Settings, load_settings, save_runtime_settings


def _write_yaml(tmp_path, text):
    path = tmp_path / "sakkath.yaml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_runtime_overlay_between_yaml_and_env(tmp_path, monkeypatch):
    yaml_path = _write_yaml(tmp_path, "voice:\n  enabled: false\n")
    runtime_path = tmp_path / "runtime.json"
    runtime_path.write_text(json.dumps({
        "voice": {"enabled": True, "tts_voice": "runtime-voice"},
    }), encoding="utf-8")
    monkeypatch.setenv("SAKKATH_VOICE__TTS_VOICE", "env-voice")

    cfg = load_settings(config_path=yaml_path, overrides={},
                        runtime_path=runtime_path)

    assert cfg.voice.enabled is True              # runtime beats yaml
    assert cfg.voice.tts_voice == "env-voice"     # env beats runtime


def test_runtime_settings_are_not_loaded_without_a_path(tmp_path):
    path = _write_yaml(tmp_path, "server:\n  port: 1111\n")
    cfg = load_settings(config_path=path, overrides={})
    assert cfg.server.port == 1111


def test_save_runtime_settings_writes_json_overlay(tmp_path):
    path = tmp_path / "runtime.json"
    save_runtime_settings({"ui": {"companion": {"enabled": True}}}, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {"ui": {"companion": {"enabled": True}}}
    assert path.read_text(encoding="utf-8").endswith("\n")


class _Overlay:
    available = True
    unavailable_reason = None

    def __init__(self):
        self.configured = []

    def configure_companion(self, **kwargs):
        self.configured.append(kwargs)


class _Capture:
    enabled = True

    def __init__(self):
        self.calls = []

    def set_enabled(self, enabled):
        self.calls.append(enabled)
        self.enabled = bool(enabled)
        return self.enabled


def _bare_app(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "RUNTIME_SETTINGS_PATH", tmp_path / "runtime.json")
    app = object.__new__(SakkathApp)
    app.settings = Settings()
    app.overlay = _Overlay()
    app.capture = _Capture()
    app._companion = {
        "enabled": False, "character": "orb", "size": "medium", "offset_px": 28,
    }
    return app


def test_apply_settings_rejects_unknown_and_invalid(monkeypatch, tmp_path):
    app = _bare_app(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="not editable"):
        app.apply_settings({"server.port": 9999})
    with pytest.raises(ValueError, match="between"):
        app.apply_settings({"security.auto_confirm_below_risk": 500})
    with pytest.raises(ValueError, match="boolean"):
        app.apply_settings({"voice.enabled": "yes"})


def test_apply_settings_persists_and_applies_side_effects(monkeypatch, tmp_path):
    app = _bare_app(monkeypatch, tmp_path)

    result = app.apply_settings({
        "ui.companion.enabled": True,
        "ui.companion.size": "large",
        "ui.exclude_from_capture": False,
        "security.auto_confirm_below_risk": 55,
    })

    assert result["ok"] is True
    assert result["restart_required"] == []
    assert app.settings.ui.companion.enabled is True
    assert app.settings.ui.companion.size == "large"
    assert app.settings.security.auto_confirm_below_risk == 55
    assert app.settings.ui.exclude_from_capture is False
    assert app.capture.calls == [False]
    assert app._companion["size"] == "large"
    assert app.overlay.configured[-1]["size"] == "large"

    saved = json.loads((tmp_path / "runtime.json").read_text(encoding="utf-8"))
    assert saved["ui"]["companion"]["enabled"] is True
    assert saved["security"]["auto_confirm_below_risk"] == 55


def test_apply_settings_reports_restart_required(monkeypatch, tmp_path):
    app = _bare_app(monkeypatch, tmp_path)
    result = app.apply_settings({
        "voice.enabled": True,
        "ui.hotkeys.enabled": False,
    })
    assert result["restart_required"] == ["ui.hotkeys", "voice"]
