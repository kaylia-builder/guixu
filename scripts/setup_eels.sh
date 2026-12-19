#!/bin/sh
# Create a separate EELS environment. Never change GUIXU's dependency lock.
set -eu
cd "$(dirname "$0")/.."
tag=tests-hegota-devnet@v0.1.0
revision=58942c65b3f1e13b4fc513d5a0b0ab22455ae252
dest=.guixu/eels
if [ ! -d "$dest/.git" ]; then
    git clone --depth 1 --single-branch --branch "$tag" \
        https://github.com/ethereum/execution-specs.git "$dest"
fi
cd "$dest"
if [ "$(git rev-parse HEAD)" != "$revision" ] || ! git diff --quiet HEAD --; then
    echo "Expected unmodified Hegotá Devnet-0 v0.1.0. Existing checkout left untouched." >&2
    exit 1
fi
"${UV_BIN:-uv}" sync --frozen --python 3.12 --no-default-groups --group test
.venv/bin/ethereum-spec-evm --help | grep -w Bogota
