"""A live smoke run. Skipped unless asked for: ``pytest -m eval`` with a model up."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from chat_eval import __main__ as cli


@pytest.mark.eval
def test_live_profile_answers_the_decline_group(tmp_path: Path) -> None:
    base_url = os.environ.get("EIFO_EVAL_BASE_URL")
    if not base_url:
        pytest.skip("set EIFO_EVAL_BASE_URL to a running llama-server (.../v1)")
    out = str(tmp_path / "live.json")
    code = cli.main(
        ["--profile", "local", "--base-url", base_url, "--group", "off-topic", "--out", out]
    )
    assert code in (0, 1)
