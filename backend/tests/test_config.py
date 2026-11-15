"""Configuration layering, secrets and security validation."""

import pytest

from sakkath.config import (
    ConfigError,
    _coerce,
    _drop_empties,
    load_settings,
    redact,
    resolve_secret,
)


def _write(tmp_path, text):
    path = tmp_path / "sakkath.yaml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_defaults_when_no_file(tmp_path):
    cfg = load_settings(config_path=None, overrides={})
    assert cfg.server.port == 8765
    assert cfg.llm.provider == "openai_compat"
    assert cfg.reminders.enabled is True
    assert cfg.reminders.check_interval_s == 1.0
    assert cfg.tools.computer_control is True
    assert cfg.tools.file_ops is True
    assert cfg.tools.shell_commands is True
    assert cfg.tools.screen_vision is True
    assert cfg.vision.ocr_engine == "auto"
    assert "git" in cfg.tools.command_allowlist


def test_yaml_then_env_then_override_layering(tmp_path, monkeypatch):
    path = _write(tmp_path, "server:\n  port: 1111\n  host: 127.0.0.1\n")
    monkeypatch.setenv("SAKKATH_SERVER__PORT", "2222")
    cfg = load_settings(config_path=path, overrides={"server": {"port": 3333}})
    assert cfg.server.port == 3333              # override wins
    cfg2 = load_settings(config_path=path, overrides={})
    assert cfg2.server.port == 2222             # env beats yaml


def test_env_coercion_types(monkeypatch):
    assert _coerce("true") is True
    assert _coerce("off") is False
    assert _coerce("null") is None
    assert _coerce("42") == 42
    assert _coerce("3.5") == 3.5
    assert _coerce("hello") == "hello"


def test_drop_empties_keeps_defaults(tmp_path):
    path = _write(tmp_path, 'memory:\n  path: ""\n')
    cfg = load_settings(config_path=path)
    assert cfg.memory.path.endswith("sakkath.db")   # empty → default, not ""


def test_public_bind_requires_token(tmp_path, monkeypatch):
    monkeypatch.delenv("SAKKATH_API_TOKEN", raising=False)
    with pytest.raises(ConfigError):
        load_settings(overrides={"server": {"host": "0.0.0.0"}})


def test_public_bind_allowed_with_token(monkeypatch):
    monkeypatch.setenv("SAKKATH_API_TOKEN", "secret")
    cfg = load_settings(overrides={"server": {"host": "0.0.0.0"}})
    assert cfg.server.host == "0.0.0.0"


def test_secret_only_from_env(monkeypatch):
    monkeypatch.delenv("MY_KEY", raising=False)
    assert resolve_secret("MY_KEY") is None
    monkeypatch.setenv("MY_KEY", "  value  ")
    assert resolve_secret("MY_KEY") == "value"


def test_redact_masks_secrets(settings, monkeypatch):
    monkeypatch.setenv(settings.llm.api_key_env, "sk-abcdef")
    dump = redact(settings)
    assert dump["llm"]["api_key"] == "***"
    assert "sk-abcdef" not in str(dump)
