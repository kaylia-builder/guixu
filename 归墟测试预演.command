#!/bin/sh
# macOS Finder entry point. Use the interpreter installed for this checkout.
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/guixu ] || [ ! -x .guixu/eels/.venv/bin/ethereum-spec-evm ]; then
    echo '请先在归墟项目目录运行 uv sync --locked 和 sh scripts/setup_eels.sh。' >&2
    exit 1
fi
out=".guixu/reports/$(date -u +%Y%m%dT%H%M%SZ)-$$"
echo '正在创建临时测试账户，执行本地迁移、转账和回滚检查。无需连接钱包。'
.venv/bin/guixu migrate-local --out "$out"
echo "报告已保存到 $PWD/$out/report.html"
if [ "${1:-}" != "--no-open" ]; then
    open "$out/report.html"
fi
