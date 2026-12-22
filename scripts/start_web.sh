#!/bin/sh
# Called by the Finder app. Do not create login items or reuse a foreign service.
set -eu
cd "$(dirname "$0")/.."
url=http://127.0.0.1:8765
ready() {
    /usr/bin/curl --noproxy '*' -fsS --max-time 1 "$url/api/health" 2>/dev/null |
        /usr/bin/grep -q '"service": "guixu"'
}
if ! ready; then
    if [ ! -x .venv/bin/python ] || [ ! -x .guixu/eels/.venv/bin/ethereum-spec-evm ]; then
        echo "请按 MIGRATION.zh.md 的说明安装本地执行环境。" >&2
        exit 1
    fi
    .venv/bin/python -m guixu.web --idle-minutes 30 </dev/null >/dev/null 2>&1 &
    service=$!
    attempts=0
    until ready; do
        if ! kill -0 "$service" 2>/dev/null || [ "$attempts" -ge 50 ]; then
            echo "启动失败。请检查端口 8765 是否被占用，或核对本地执行环境。" >&2
            exit 1
        fi
        attempts=$((attempts+1))
        sleep 0.2
    done
fi
if [ "${1:-}" != "--no-open" ]; then
    /usr/bin/open "$url/"
fi
