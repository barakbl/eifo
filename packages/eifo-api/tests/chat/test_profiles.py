from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from eifo_api.app import create_app
from eifo_api.chat.models.registry import ADAPTERS, build_model, register_adapter
from eifo_api.chat.profiles import (
    ChatConfigError,
    load_profiles,
    make_profile,
    startup_check,
)
from eifo_core.settings import ChatProfile, Settings

PAID_TOML = """
[chat]
active = "paid"

[chat.profiles.paid]
adapter = "openai"
model = "big"
base_url = "https://example.invalid/v1"
key = "acme"
requires_key = true
label = "Big"
extra = { chat_template_kwargs = { enable_thinking = false } }
price = { input = 3000000, output = 15000000 }

[chat.profiles.paid.capabilities]
advice = true
max_steps = 5

[chat.keys]
acme = "from-toml"
"""


def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, toml: str) -> Settings:
    cfg = tmp_path / "eifo.toml"
    cfg.write_text(toml, encoding="utf-8")
    monkeypatch.setenv("EIFO_CONFIG_FILE", str(cfg))
    return Settings()


def test_default_is_local_without_advice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EIFO_CONFIG_FILE", "config/does-not-exist.toml")
    chat = Settings().chat
    assert chat.active == "local"
    local = chat.profiles["local"]
    assert local.capabilities.advice is False
    assert local.capabilities.max_steps == 2
    profile = load_profiles(Settings())["local"]
    assert profile.configured and profile.api_key is None


def test_toml_profile_parses_with_extra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings(tmp_path, monkeypatch, PAID_TOML)
    p = s.chat.profiles["paid"]
    assert p.extra == {"chat_template_kwargs": {"enable_thinking": False}}
    assert p.capabilities.advice is True and p.capabilities.max_steps == 5
    assert p.price.input == 3_000_000 and p.price.cached_read == 0


def test_key_comes_only_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = _settings(tmp_path, monkeypatch, PAID_TOML)
    missing = make_profile("paid", s.chat.profiles["paid"], {})
    assert not missing.configured and missing.api_key is None  # the TOML keys table is ignored
    env = {"EIFO_CHAT__KEYS__ACME": "sekret"}
    got = make_profile("paid", s.chat.profiles["paid"], env)
    assert got.configured and got.api_key == "sekret"
    assert "sekret" not in repr(got)


def test_key_defaults_to_the_profile_key() -> None:
    cfg = ChatProfile(requires_key=True)
    assert make_profile("other", cfg, {"EIFO_CHAT__KEYS__OTHER": "k"}).configured


def test_env_keys_do_not_break_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EIFO_CHAT__KEYS__ACME", "x")
    assert Settings().chat.active == "local"


def test_unknown_adapter_is_a_startup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = _settings(tmp_path, monkeypatch, '[chat.profiles.local]\nadapter = "nope"\n')
    with pytest.raises(ChatConfigError, match="nope"):
        startup_check(s)
    with pytest.raises(ChatConfigError):
        create_app(s)


def test_active_must_exist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        _settings(tmp_path, monkeypatch, '[chat]\nactive = "ghost"\n')


def test_registry_maps_openai_and_builds_registered_adapters() -> None:
    assert "openai" in ADAPTERS
    profile = make_profile("local", ChatProfile(), {})
    with pytest.raises(NotImplementedError):
        build_model(profile)
    sentinel = object()
    try:
        register_adapter("probe", lambda p: sentinel)  # type: ignore[arg-type,return-value]
        assert build_model(make_profile("x", ChatProfile(adapter="probe"), {})) is sentinel
    finally:
        del ADAPTERS["probe"]
    with pytest.raises(KeyError):
        build_model(make_profile("x", ChatProfile(adapter="probe"), {}))
