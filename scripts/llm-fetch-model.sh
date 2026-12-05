#!/bin/sh
# One-shot model download for the `llm` service (see docs/ops-llm.md).
# Env: EIFO_LLM__MODEL_URL, EIFO_LLM__MODEL_FILE, EIFO_LLM__MODEL_SHA256.
# The volume is mounted at /models (override with MODELS_DIR). Runs in the
# curlimages/curl image, so only busybox tools are assumed.
set -eu

dir="${MODELS_DIR:-/models}"
url="${EIFO_LLM__MODEL_URL:?EIFO_LLM__MODEL_URL is not set}"
file="${EIFO_LLM__MODEL_FILE:?EIFO_LLM__MODEL_FILE is not set}"
want="${EIFO_LLM__MODEL_SHA256:-}"

if [ -z "$want" ]; then
    echo "EIFO_LLM__MODEL_SHA256 is empty: refusing to use an unverified model." >&2
    echo "Take the sha256 from the model's Hugging Face file page and set it." >&2
    exit 1
fi

sum() { sha256sum "$1" | cut -d' ' -f1; }

if [ -f "$dir/$file" ] && [ "$(sum "$dir/$file")" = "$want" ]; then
    echo "$file present, sha256 ok"
    exit 0
fi

echo "downloading $url"
curl -fL --retry 5 --retry-delay 5 -C - -o "$dir/$file.part" "$url"
got="$(sum "$dir/$file.part")"
if [ "$got" != "$want" ]; then
    rm -f "$dir/$file.part"
    echo "sha256 mismatch for $file: expected $want, got $got" >&2
    exit 1
fi
mv "$dir/$file.part" "$dir/$file"
echo "$file downloaded, sha256 ok"
