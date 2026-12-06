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
    cfg = ChatProfile(requires_key=True, base_url="http://127.0.0.1:8080/v1")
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


def test_a_deadline_shorter_than_the_provider_timeout_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    short = "[chat]\nprovider_timeout_seconds = 60\nturn_deadline_seconds = 45\n"
    with caplog.at_level("WARNING", logger="eifo_api.chat.profiles"):
        startup_check(_settings(tmp_path, monkeypatch, short))
    assert "can never fire" in caplog.text
    caplog.clear()
    even = "[chat]\nprovider_timeout_seconds = 60\nturn_deadline_seconds = 60\n"
    with caplog.at_level("WARNING", logger="eifo_api.chat.profiles"):
        startup_check(_settings(tmp_path, monkeypatch, even))
    assert "can never fire" not in caplog.text


def test_active_must_exist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        _settings(tmp_path, monkeypatch, '[chat]\nactive = "ghost"\n')


def test_registry_maps_openai_and_builds_registered_adapters() -> None:
    assert "openai" in ADAPTERS
    profile = make_profile("local", ChatProfile(base_url="http://127.0.0.1:8080/v1"), {})
    assert build_model(profile).label == "local"
    sentinel = object()
    try:
        register_adapter("probe", lambda p: sentinel)  # type: ignore[arg-type,return-value]
        assert build_model(make_profile("x", ChatProfile(adapter="probe"), {})) is sentinel
    finally:
        del ADAPTERS["probe"]
    with pytest.raises(KeyError):
        build_model(make_profile("x", ChatProfile(adapter="probe"), {}))


def test_openai_profile_without_base_url_is_not_configured(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from eifo_api.chat import profiles as profiles_module

    monkeypatch.setattr(profiles_module, "_warned_no_base_url", set())
    config = ChatProfile(model="m", base_url="")
    with caplog.at_level("WARNING", logger="eifo_api.chat.profiles"):
        first = make_profile("nowhere", config)
        second = make_profile("nowhere", config)
    assert not first.configured and not second.configured
    assert len([r for r in caplog.records if "no base_url" in r.getMessage()]) == 1


def test_empty_base_url_never_builds_a_client(monkeypatch: pytest.MonkeyPatch) -> None:
    import openai

    from eifo_api.chat.models import openai_compat

    built: list[dict[str, object]] = []

    def fake(**kwargs: object) -> object:
        built.append(kwargs)
        return object()

    monkeypatch.setattr(openai_compat, "AsyncOpenAI", fake)
    empty = make_profile("nowhere", ChatProfile(model="m", base_url=""))
    with pytest.raises(ValueError, match="no base_url"):
        openai_compat.OpenAICompatModel(empty)
    assert built == []
    ok = make_profile("here", ChatProfile(model="m", base_url="http://llm:8080/v1"))
    openai_compat.OpenAICompatModel(ok)
    assert built[0]["base_url"] == "http://llm:8080/v1"
    assert openai.AsyncOpenAI is not fake


def test_runtime_reports_an_unconfigured_profile_as_unavailable() -> None:
    import asyncio

    from eifo_api.chat.runtime import ChatRuntime

    calls: list[object] = []
    app = create_app(Settings(_env_file=None))  # type: ignore[call-arg]
    runtime = ChatRuntime(app, model_factory=lambda p: calls.append(p) or object())  # type: ignore[arg-type,func-returns-value]
    profile = make_profile("nowhere", ChatProfile(model="m", base_url=""))
    assert asyncio.run(runtime.available(profile)) is False
    assert calls == []
