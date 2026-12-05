# Chat eval results (#201)

**Status: not run yet.** The golden set and runner are in
`packages/eifo-api/tests/chat_eval/` (see its README). The numbers below need a
run on the prod VM (4 x Neoverse-N1, 23 GB RAM, no GPU) with `llm` limited to
`cpus: 3`; they cannot be measured from a development machine. No default model
has been changed.

## Bar to become the default

| Metric | Bar |
|---|---|
| Tool and argument accuracy | >= 90% |
| Decline accuracy (off-topic declined, on-topic not declined) | >= 98% |
| Invented titles | 0 |
| Plain search, done, p50 | <= 15 s |
| Two-call turn (lookup then list), done, p50 | <= 30 s |

## Candidates

Same runtime (`llama-server` from ticket 1), same prefix, same golden set,
3 runs of each timed case.

| Metric | GLM-4-9B-0414 Q4_K_M | smaller GLM GGUF with tools | Qwen3-4B (reasoning off) |
|---|---|---|---|
| Tool and argument accuracy | - | - | - |
| Declined when off-topic | - | - | - |
| Not declined when on-topic | - | - | - |
| Reply language | - | - | - |
| Invented titles | - | - | - |
| Plain search first cards p50 / p95 | - | - | - |
| Plain search done p50 / p95 | - | - | - |
| Two-call first cards p50 / p95 | - | - | - |
| Two-call done p50 / p95 | - | - | - |
| Prompt tokens/s | - | - | - |
| Generation tokens/s | - | - | - |
| Verdict | - | - | - |

Earlier benchmark (2026-12-02, 3 of 4 cores): prompt reading about 17-19 tok/s;
writing about 4.4 tok/s for GLM 9B and 2.5 tok/s for Qwen3 4B. Ollama's GLM
template dropped the tools, which is why the eval runs against `llama-server`.

## `api` health during the run

Not measured yet. Poll `api`'s health endpoint during each run and record the
worst response here.

## Verdict

Not decided. When the runs are done: set the default model (`[llm]` in
`settings.py`, the `docker-compose.yml` defaults, `config/eifo.example.toml`,
`docs/ops-llm.md`) to the best candidate that passes the bar, or, if none
passes, post the numbers on #201 and stop: the umbrella (#193) then decides
between a smaller prompt, another model, or other hardware.
