"""Tool-call check for the local model: one Chat Completions request with one tool.

Run on the box after deploy:

    docker compose exec api python /app/scripts/llm-check.py

Exits 0 when a ``tool_calls`` entry comes back with arguments that parse as a
JSON object, 1 when the answer has no usable tool call, 2 when the server cannot
be reached. Prints prompt and generation tokens/s. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE_URL = "http://llm:8080/v1"
DEFAULT_MODEL = "qwen3-4b-instruct-2507"

TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather in a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "City name"}},
            "required": ["city"],
        },
    },
}


def build_request(model: str) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [{"role": "user", "content": "What is the weather in Tel Aviv right now?"}],
        "tools": [TOOL],
        "tool_choice": "auto",
        "temperature": 0,
        "max_tokens": 256,
    }


def post(base_url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    if not isinstance(data, dict):
        raise ValueError("response is not a JSON object")
    return data


def extract_tool_arguments(response: dict[str, Any]) -> dict[str, Any]:
    """Return the first tool call's parsed arguments, or raise ValueError."""
    try:
        calls = response["choices"][0]["message"].get("tool_calls")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError(f"unexpected response shape: {exc!r}") from exc
    if not calls:
        raise ValueError("no tool_calls in the response")
    raw = calls[0].get("function", {}).get("arguments")
    try:
        args = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"tool arguments are not valid JSON: {raw!r}") from exc
    if not isinstance(args, dict):
        raise ValueError(f"tool arguments are not a JSON object: {raw!r}")
    return args


def rates(response: dict[str, Any], elapsed: float) -> tuple[float | None, float | None]:
    """Prompt and generation tokens/s: server timings, else usage over wall time."""
    timings = response.get("timings")
    if isinstance(timings, dict) and "prompt_per_second" in timings:
        return timings.get("prompt_per_second"), timings.get("predicted_per_second")
    gen = (response.get("usage") or {}).get("completion_tokens")
    # Wall time covers both phases, so without timings this is only a floor.
    if elapsed > 0 and gen:
        return None, gen / elapsed
    return None, None


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tool-call check for the local model.")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=float, default=600.0)
    args = ap.parse_args(argv)

    start = time.monotonic()
    try:
        response = post(args.base_url, build_request(args.model), args.timeout)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"FAIL: request to {args.base_url} failed: {exc}", file=sys.stderr)
        return 2
    elapsed = time.monotonic() - start

    usage = response.get("usage") or {}
    prompt_tps, gen_tps = rates(response, elapsed)
    print(f"prompt tokens:     {usage.get('prompt_tokens', '?')}")
    print(f"generated tokens:  {usage.get('completion_tokens', '?')}")
    print(f"prompt tokens/s:   {_fmt(prompt_tps)}")
    print(f"generation tok/s:  {_fmt(gen_tps)}")
    print(f"wall time:         {elapsed:.1f}s")

    try:
        tool_args = extract_tool_arguments(response)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"OK: tool call with arguments {json.dumps(tool_args, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
