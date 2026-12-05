"""``python -m chat_eval --profile local``: score one chat profile, never in CI."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from chat_eval.cases import GROUPS, load_cases
from chat_eval.report import check_bar, format_table, summarize, to_json
from chat_eval.runner import EvalAbortError, EvalResult, evaluate
from eifo_api.chat.models.registry import build_model
from eifo_api.chat.profiles import Profile, make_profile
from eifo_api.chat.prompt import build_tool_specs, render_prefix
from eifo_core.settings import get_settings
from eifo_mcp.client import EifoClient
from eifo_mcp.server import build_server

RESULTS_DIR = Path(__file__).parent / "results"


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="chat_eval", description=__doc__)
    p.add_argument("--profile", required=True, help="a profile name from [chat.profiles]")
    p.add_argument("--base-url", help="override the profile's base_url (e.g. http://llm:8080/v1)")
    p.add_argument("--model", help="override the profile's model name")
    p.add_argument("--group", action="append", choices=GROUPS, help="only these groups")
    p.add_argument("--runs", type=int, default=3, help="runs of each timed case (default 3)")
    p.add_argument("--out", type=Path, help="JSON report path (default: results/ in chat_eval)")
    p.add_argument("--force", action="store_true", help="run even when CI is set")
    return p.parse_args(argv)


def resolve_profile(args: argparse.Namespace) -> Profile:
    profiles = get_settings().chat.profiles
    if args.profile not in profiles:
        raise SystemExit(f"unknown profile {args.profile!r}; have: {', '.join(sorted(profiles))}")
    profile = make_profile(args.profile, profiles[args.profile])
    if args.base_url:
        profile = dataclasses.replace(profile, base_url=args.base_url)
    if args.model:
        profile = dataclasses.replace(profile, model=args.model)
    return profile


def server_props(base_url: str) -> dict[str, Any] | str:
    """llama-server's ``/props`` (its build and loaded model), or why it was not read."""
    url = base_url.rstrip("/").removesuffix("/v1") + "/props"
    try:
        response = httpx.get(url, timeout=5.0)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return f"unavailable: {exc}"
    return data if isinstance(data, dict) else "unavailable: unexpected answer"


async def _prefix() -> tuple[str, list[dict[str, Any]]]:
    # The tools are never run by this server: it only supplies the real schemas.
    server = build_server(EifoClient("http://localhost", "chat-eval"))
    specs = build_tool_specs(await server.list_tools())
    return render_prefix(specs), specs


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if os.environ.get("CI") and not args.force:
        print(
            "chat_eval needs a live model and never runs in CI (use --force to override).",
            file=sys.stderr,
        )
        return 2
    profile = resolve_profile(args)
    cases = [c for c in load_cases() if not args.group or c.group in args.group]
    model = build_model(profile)

    async def go() -> tuple[str, EvalResult]:
        prefix, specs = await _prefix()
        result = await evaluate(
            model,
            prefix,
            specs,
            cases,
            repeats=args.runs,
            progress=lambda line: print(line, file=sys.stderr),
        )
        return prefix, result

    try:
        prefix, result = asyncio.run(go())
    except EvalAbortError as exc:
        print(f"aborted: {exc}", file=sys.stderr)
        return 3
    summary = summarize(result)
    bar = check_bar(summary)
    print(format_table(f"{profile.key} ({profile.model or 'default model'})", summary, bar))
    environment = {
        "profile": profile.key,
        "model": profile.model,
        "base_url": profile.base_url,
        "cases": len(cases),
        "runs": args.runs,
        "prefix_chars": len(prefix),
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "server_props": server_props(profile.base_url),
    }
    out = args.out or RESULTS_DIR / f"{profile.key}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(to_json(result, summary, bar, environment), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nJSON written to {out}")
    return 0 if all(line.ok for line in bar) else 1


if __name__ == "__main__":
    raise SystemExit(main())
