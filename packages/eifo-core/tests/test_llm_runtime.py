"""The local model runtime: compose wiring, config defaults, and the check script."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from eifo_core.settings import LlmConfig, Settings

ROOT = Path(__file__).resolve().parents[3]


def _compose() -> dict[str, Any]:
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _default(var: str) -> str:
    """The ``${var:-default}`` default for ``var`` in docker-compose.yml."""
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    match = re.search(r"\$\{" + re.escape(var) + r":-([^}]*)\}", text)
    assert match, var
    return match.group(1)


def test_llm_service_is_internal_and_limited() -> None:
    llm = _compose()["services"]["llm"]
    assert "ports" not in llm
    assert llm["cpus"] == 3
    assert llm["mem_limit"] == "10g"
    assert llm["restart"] == "unless-stopped"
    assert "/health" in " ".join(llm["healthcheck"]["test"])
    assert "llm-models" in " ".join(llm["volumes"])
    assert "llm-models" in _compose()["volumes"]


def test_llm_flags() -> None:
    cmd = [str(c) for c in _compose()["services"]["llm"]["command"]]
    joined = " ".join(cmd)
    for flag in (
        "--jinja",
        "--threads 3",
        "--ctx-size 8192",
        "--parallel 1",
        "--reasoning-budget 0",
        "--cache-reuse",
    ):
        assert flag in joined, flag


def test_api_does_not_depend_on_llm() -> None:
    for name in ("api", "fetcher"):
        assert "llm" not in _compose()["services"][name]["depends_on"]


def test_compose_defaults_match_llm_config() -> None:
    cfg = LlmConfig()
    assert _default("EIFO_LLM__MODEL_URL") == cfg.model_url
    assert _default("EIFO_LLM__MODEL_FILE") == cfg.model_file
    assert _default("EIFO_LLM__MODEL_NAME") == cfg.model_name
    assert _default("EIFO_LLM__MODEL_SHA256") == cfg.model_sha256


def test_llm_config_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EIFO_CONFIG_FILE", "does-not-exist.toml")
    monkeypatch.setenv("EIFO_LLM__MODEL_URL", "https://example.test/m.gguf")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.llm.model_url == "https://example.test/m.gguf"
    assert settings.llm.base_url == "http://llm:8080/v1"


def test_fetch_script_refuses_empty_sha256(tmp_path: Path) -> None:
    sh = ROOT / "scripts" / "llm-fetch-model.sh"
    proc = subprocess.run(
        ["sh", str(sh)],
        env={
            "PATH": "/usr/bin:/bin",
            "MODELS_DIR": str(tmp_path),
            "EIFO_LLM__MODEL_URL": "http://invalid.test/m.gguf",
            "EIFO_LLM__MODEL_FILE": "m.gguf",
            "EIFO_LLM__MODEL_SHA256": "",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "refusing" in proc.stderr


# --- scripts/llm-check.py -----------------------------------------------------


def _check_module() -> ModuleType:
    path = ROOT / "scripts" / "llm-check.py"
    spec = importlib.util.spec_from_file_location("llm_check", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["llm_check"] = module
    spec.loader.exec_module(module)
    return module


def _response(arguments: str | None, timings: bool = True) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": ""}
    if arguments is not None:
        message["tool_calls"] = [
            {"type": "function", "function": {"name": "get_weather", "arguments": arguments}}
        ]
    out: dict[str, Any] = {
        "choices": [{"message": message}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
    }
    if timings:
        out["timings"] = {"prompt_per_second": 12.5, "predicted_per_second": 3.25}
    return out


def test_check_ok(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _check_module()
    resp = _response(json.dumps({"city": "Tel Aviv"}))
    monkeypatch.setattr(mod, "post", lambda *a, **k: resp)
    assert mod.main(["--base-url", "http://x/v1"]) == 0
    out = capsys.readouterr().out
    assert "12.5" in out and "3.2" in out and "Tel Aviv" in out


def test_check_falls_back_to_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _check_module()
    resp = _response('{"city": "x"}', timings=False)
    monkeypatch.setattr(mod, "post", lambda *a, **k: resp)
    assert mod.main([]) == 0
    assert "prompt tokens/s:   n/a" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [None, "not json", "[1]"])
def test_check_bad_tool_call(monkeypatch: pytest.MonkeyPatch, arguments: str | None) -> None:
    mod = _check_module()
    resp = _response(arguments)
    monkeypatch.setattr(mod, "post", lambda *a, **k: resp)
    assert mod.main([]) == 1


def test_check_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _check_module()

    def boom(*a: Any, **k: Any) -> dict[str, Any]:
        raise OSError("refused")

    monkeypatch.setattr(mod, "post", boom)
    assert mod.main([]) == 2


def test_check_bad_shape() -> None:
    mod = _check_module()
    with pytest.raises(ValueError):
        mod.extract_tool_arguments({"choices": []})


def test_compose_pins_the_llama_image() -> None:
    assert "server-b13004" in _default("EIFO_LLM_IMAGE")


def test_defaults_are_qwen3_with_a_checksum() -> None:
    cfg = LlmConfig()
    assert cfg.model_name == "qwen3-4b-instruct-2507"
    assert re.fullmatch(r"[0-9a-f]{64}", cfg.model_sha256)


def test_env_example_and_example_config_do_not_mention_glm() -> None:
    for name in (".env.example", "config/eifo.example.toml", "docker-compose.yml"):
        assert "glm" not in (ROOT / name).read_text(encoding="utf-8").lower().replace(
            "glm's", ""
        ), name


def test_no_chat_section_gives_a_local_profile_on_the_llm_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EIFO_CONFIG_FILE", "does-not-exist.toml")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    local = settings.chat.profiles["local"]
    assert local.base_url == "http://llm:8080/v1"
    assert local.model == settings.llm.model_name == "qwen3-4b-instruct-2507"


def test_llm_overrides_flow_into_the_default_local_profile() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm={"model_name": "other", "base_url": "http://elsewhere:9/v1"},
    )
    local = settings.chat.profiles["local"]
    assert (local.model, local.base_url) == ("other", "http://elsewhere:9/v1")


def test_an_explicit_local_profile_is_not_overwritten() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        chat={"profiles": {"local": {"model": "mine", "base_url": "http://x:1/v1"}}},
    )
    local = settings.chat.profiles["local"]
    assert (local.model, local.base_url) == ("mine", "http://x:1/v1")
