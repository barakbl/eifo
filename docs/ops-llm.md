# Local model runtime (`llm`)

Part of Chat (umbrella #193, ticket #194). No Chat code uses it yet; this makes
the model available and healthy.

## What it is

The `llm` compose service runs llama.cpp's `llama-server` (official arm64 image)
and serves a GGUF over an OpenAI-compatible API at `http://llm:8080/v1`. It
is on the internal compose network only (no host port), so only `api` reaches it.
Model name in requests: `qwen3-4b-instruct-2507`. Default model:
Qwen3-4B-Instruct-2507, Q4_K_M. The image is pinned to
`ghcr.io/ggml-org/llama.cpp:server-b13004` (verified on prod: `--jinja`,
`--reasoning-budget` and `--cache-reuse` all exist), not the floating `:server`.

Why not GLM-4-9B-0414 (the first default): on prod, `llama-server` (`--jinja`)
does not parse the way GLM writes a tool call, so no `tool_calls` come back, and
the model then invents the result. `scripts/llm-check.py` failed with:

```
get_weather\n{"city": "Tel Aviv"}get_weather\n{"city": "Tel Aviv", "weather": "Sunny"}\nThe current weather in Tel Aviv is Sunny.
```

The umbrella (#193) had only measured tool calling under Ollama. Qwen3-4B-Instruct-2507
passes the same check on the same server:

| | GLM-4-9B-0414 | Qwen3-4B-Instruct-2507 |
|---|---|---|
| Tool call | none (text) | `get_weather {"city": "Tel Aviv"}`, 2 of 2 |
| Generation | 3.9 tok/s | 8 tok/s |
| Check wall time | 10 to 25 s | 2.7 s (10.5 s cold) |
| RAM | 5.2 GB | 3.6 GB |

Why `llama-server` and not Ollama: on 2026-12-02 we measured on the prod VM that
Ollama's `glm4:9b` template drops the tools. The model never saw them and made no
tool calls; the prompt was about 930 tokens instead of about 3.6k. `--jinja` uses
the model's own chat template, which handles tools. (The other numbers measured
that day, such as tokens/s, are in the umbrella, #193.)

`api` does **not** depend on `llm`. Eifo starts and works without it; Chat will
report "unavailable" (ticket 6).

## Resources

Prod is 4 x Neoverse-N1, 23 GB RAM, no GPU. `llm` is limited to `cpus: 3` and
`mem_limit: 10g`, so `api`, `fetcher` and monitoring keep a core. Flags:
`--jinja --threads 3 --ctx-size 8192 --parallel 1 --reasoning-budget 0
--cache-reuse 256`. `--reasoning-budget 0` turns thinking off (the Instruct-2507
model is not a thinking model, so this is belt and braces; if a changed image lacks the flag,
use `--chat-template-kwargs '{"enable_thinking":false}'`). `--cache-reuse` lets
the fixed chat prefix be read once rather than every turn.

## Model download

`llm-init` is a one-shot service that runs before `llm`. If the GGUF is missing
from the `llm-models` volume it downloads it to `*.part`, checks the sha256 and
renames it. **An empty sha256 is refused**: the model is never used unverified.

The URL, file name, sha256 and model name are `[llm]` in `config/eifo.toml` and,
because compose cannot read TOML, `EIFO_LLM__MODEL_URL`, `EIFO_LLM__MODEL_FILE`,
`EIFO_LLM__MODEL_SHA256` and `EIFO_LLM__MODEL_NAME` in `.env`. The defaults in
`docker-compose.yml` and `LlmConfig` are kept equal by a test.

The sha256 has a default now (the LFS "SHA256" from the model's Hugging Face
file page); set `EIFO_LLM__MODEL_SHA256` only when you change the model.

### Image tag and flags

The image defaults to the pinned `ghcr.io/ggml-org/llama.cpp:server-b13004`. If you
move `EIFO_LLM_IMAGE` to another `b####` tag, first run
`docker compose run --rm --entrypoint /app/llama-server llm --help` to confirm
`--reasoning-budget` and `--cache-reuse` exist. A rejected flag makes the
container crash-loop under `restart: unless-stopped`.

`llm-init` runs as root (`user: "0"`) because a fresh named volume is root-owned
and the curl image's default user cannot write to it; `llm` mounts it read-only.

## Changing the model

1. Set the four `EIFO_LLM__*` variables in `.env` (URL, file, sha256, name).
2. `docker compose up -d llm-init llm`.
3. Delete the old GGUF: `docker compose run --rm --entrypoint rm llm-init /models/<old file>`.

## Check script

After deploy: `docker compose exec api python /app/scripts/llm-check.py`
(`--base-url`, `--model` to override). It sends one Chat Completions request with
one tool (`get_weather`) and asserts a `tool_calls` entry with arguments that parse
as a JSON object. It prints prompt tokens, generated tokens, prompt tokens/s,
generation tokens/s (from llama-server's `timings`; `n/a` or a wall-time floor if
absent) and wall time. Exit 0 = ok, 1 = no usable tool call, 2 = server unreachable.

## Chat profile

Chat's `local` profile must point at `http://llm:8080/v1` with model
`qwen3-4b-instruct-2507`. With no `[chat]` section it does so by itself: an empty
`model` or `base_url` on the `local` profile is taken from `[llm]` (`model_name`,
`base_url`). An `openai` profile with an empty `base_url` is reported as not
configured; it never falls back to the SDK default, `api.openai.com`. See
`[chat.profiles.local]` in `config/eifo.example.toml`.

## Timeouts and dead requests

llama.cpp on the prod host (3 ARM cores) reads *new* prompt tokens at about 10-12
tokens/s (the `prompt eval time` line of every turn). The cached prefix is free, so
a step that only adds a short tool result is fast, but a step that has to read a
1,000-token result needs about 90 s. That is what made `taste_profile` turns time out.

What the code does about it:

- `max_tool_result_chars` (per profile, `capabilities`; `local` ships with 800) caps
  what the model reads of one tool result. Over it, the result is rebuilt smaller
  (`taste_profile`: top entries with names, ids and averages; listings: id, name,
  year, score; never cut JSON). The cards the member sees are untouched, and the debug
  trace shows the compacted text that was sent. ~800 chars is ~250 tokens, about 25 s.
- `[chat] provider_timeout_seconds` is the per-read timeout of the model call.
  Exceeding it ends the turn as `timeout` ("That took too long..."), not `unavailable`
  (refused connection, 5xx). `timeout` counts toward the member's quota; `unavailable`
  does not.
- `[chat] turn_deadline_seconds` (default 45) is the cut-off for the whole turn. Prod
  should set both to 60: `provider_timeout_seconds = turn_deadline_seconds = 60`. A
  deadline under the provider timeout logs a warning at startup, since the provider
  timeout can then never fire.

### Does a cancelled request free the llama slot?

- Client side (read from the code): when the turn gives up on a step, `_within` cancels
  the read. The adapter's `_consume` closes the SDK stream in a `finally`
  (`openai_compat.py`), which closes the httpx response and so the TCP connection, and
  the turn loop also calls `stream.aclose()` (`turn.py`, `_model_step`). A cancel before
  the first byte cancels the request itself. So the client does let go.
- Server side (**expected behaviour, not measured here; verify on the host**):
  llama-server notices a closed connection only between decode batches. While it is in
  prompt evaluation it works through the batch it is on, and on this host that kept the
  slot busy for about 60-90 s after a cancel (seen in the #225 trace). A smaller
  `--ubatch-size` (e.g. `-ub 128`) makes batches shorter, so the cancel should be noticed
  sooner, at some cost to prompt speed. `--n-predict` only bounds generation, not prompt
  evaluation, so it does not help here. Try `-ub` and watch the slot after a cancelled
  turn (`curl localhost:8080/slots`) before relying on it.
- Shrinking tool results is the real fix: a step that reads little prompt is short, so
  there is little to cancel.

## Deploy note for the owner

`docs.internal.local/deploy.sh` is not in git. It must add:

- the `llm-init` and `llm` services and the `llm-models` volume (from `docker-compose.yml`);
- the `scripts/` directory (mounted into `llm-init`, copied into the image for the check script);
- about 6 GB of disk for the model; the first start downloads it;
- `EIFO_LLM__MODEL_SHA256` in `.env` (see above).
