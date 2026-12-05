# Local model runtime (`llm`)

Part of Chat (umbrella #193, ticket #194). No Chat code uses it yet; this makes
the model available and healthy.

## What it is

The `llm` compose service runs llama.cpp's `llama-server` (official arm64 image)
and serves a GLM GGUF over an OpenAI-compatible API at `http://llm:8080/v1`. It
is on the internal compose network only (no host port), so only `api` reaches it.
Model name in requests: `glm-4-9b-0414`. Default model: GLM-4-9B-0414, Q4_K_M.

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
--cache-reuse 256`. `--reasoning-budget 0` turns thinking off (GLM-4-0414 is not
a thinking model, so this is belt and braces; if the pinned image lacks the flag,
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

> The sha256 default is empty in this change: it must be copied from the model's
> Hugging Face file page (the LFS "SHA256" of the file) before first start. The
> model URL (bartowski `THUDM_GLM-4-9B-0414-GGUF`) was not checked against the
> live repo either; confirm it resolves.

### Image tag and flags (owner to verify)

The image defaults to the floating `ghcr.io/ggml-org/llama.cpp:server`. Before
the first deploy, pick a `b####` build tag, set `EIFO_LLM_IMAGE` to it in `.env`,
and run `docker compose run --rm --entrypoint /app/llama-server llm --help` to
confirm `--reasoning-budget` and `--cache-reuse` exist. If `--reasoning-budget`
is missing, replace it with `--chat-template-kwargs '{"enable_thinking":false}'`
(GLM-4-0414 is not a thinking model, so this is belt and braces). A rejected
flag makes the container crash-loop under `restart: unless-stopped`.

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

Chat's `local` profile (mechanism in ticket 2) points at `http://llm:8080/v1`
with model `glm-4-9b-0414`; see the commented example in `config/eifo.example.toml`.

## Deploy note for the owner

`docs.internal.local/deploy.sh` is not in git. It must add:

- the `llm-init` and `llm` services and the `llm-models` volume (from `docker-compose.yml`);
- the `scripts/` directory (mounted into `llm-init`, copied into the image for the check script);
- about 6 GB of disk for the model; the first start downloads it;
- `EIFO_LLM__MODEL_SHA256` in `.env` (see above).
