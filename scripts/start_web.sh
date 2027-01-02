#!/bin/sh
# Called by the Finder app. Do not create login items or reuse a foreign service.
set -eu
cd "$(dirname "$0")/.."
port=8765
url=http://127.0.0.1:$port
health() {
    /usr/bin/curl --noproxy '*' -fsS --max-time 1 "$url/api/health" 2>/dev/null
}
ready() {
    health | /usr/bin/grep -q '"service": "guixu".*"reportTtl":'
}
# Leave the previous version and any in-memory work untouched while upgrading.
if ! ready && health | /usr/bin/grep -q '"service": "guixu"'; then
    port=8766
    url=http://127.0.0.1:$port
fi
if ! ready; then
    if [ ! -x .venv/bin/python ] || [ ! -x .guixu/eels/.venv/bin/ethereum-spec-evm ]; then
        echo "请按 MIGRATION.zh.md 的说明安装本地执行环境。" >&2
        exit 1
    fi
    .venv/bin/python -m guixu.web --port "$port" --idle-minutes 30 </dev/null >/dev/null 2>&1 &
    service=$!
    attempts=0
    until ready; do
        if ! kill -0 "$service" 2>/dev/null || [ "$attempts" -ge 50 ]; then
            echo "启动失败。请检查端口 $port 是否被占用，或核对本地执行环境。" >&2
            exit 1
        fi
        attempts=$((attempts+1))
        sleep 0.2
    done
fi
if [ "${1:-}" != "--no-open" ]; then
    /usr/bin/open "$url/"
else
    printf '%s\n' "$url"
fi
