"""Portable, script-free experiment reports. All amounts come from the run."""

import base64
import json
from datetime import datetime
from html import escape
from pathlib import Path


def eth(wei):
    whole, fraction = divmod(wei, 10**18)
    return f"{whole}.{fraction:018d}".rstrip("0").rstrip(".")


def table(headings, rows):
    head = "".join(f"<th scope=col>{escape(title)}</th>" for title in headings)
    body = []
    for row in rows:
        cells = "".join(
            f'<td data-label="{escape(title)}">{escape(str(value))}</td>'
            for title, value in zip(headings, row, strict=True)
        )
        body.append(f"<tr>{cells}</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def write_page(out, report, mode, title, description, body, *, passed):
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    stamp = datetime.now().astimezone().isoformat(timespec="seconds", sep=" ")
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>归墟 · {escape(mode)} · 迁移预演报告</title><style>{css}</style></head>
<body><main>
<header><strong>归墟 <span>GUIXU</span></strong><a href="migration.json">查看原始 JSON ↗</a></header>
<article class="{"ok" if passed else "warn"}">
<b>抗量子迁移预演报告　/　{escape(mode)}</b>
<h1>{escape(title)}</h1><p>{escape(description)}</p>
<div>账户 <code>{escape(report["address"])}</code></div>
</article>
{body}
<footer>仅在沙盒执行，未广播交易。临时密钥未保存，请勿向实验地址转账。
未验证代币和 NFT 转移、DeFi 仓位操作、L2 或跨链兼容性。
<br>{escape(report["engine"])} · <code>{escape(report["revision"])}</code><br>生成时间 {stamp}</footer>
</main></body></html>"""
    if out is None:
        # A single browser download must also work offline without a sibling JSON file.
        encoded = base64.b64encode(json.dumps(report, indent=2).encode()).decode()
        return page.replace(
            'href="migration.json">查看原始 JSON ↗',
            f'href="data:application/json;base64,{encoded}" download="migration.json">下载原始 JSON',
        )
    (out / "report.html").write_text(page, encoding="utf-8")


LOCAL_PATH = [
    ("old_transfer", "旧密钥转账"),
    ("deploy_wallet", "部署钱包"),
    ("delegate", "委托钱包"),
    ("migrate", "切换密钥并自检"),
    ("pq_transfer", "新密钥转账"),
]


def local_summary(report):
    """Use decimal strings so JavaScript cannot round balances in wei."""
    steps = {s["name"]: s for s in report["steps"]}
    transfer = steps["pq_transfer"]
    after = transfer["after"]
    return {
        "received": eth(after["receiver_wei"] - transfer["before"]["receiver_wei"]),
        "total": eth(after["receiver_wei"]),
        "balance": eth(after["balance_wei"]),
        "hash": transfer["transaction_hash"],
        "recipient": report["recipient"],
        "fee": sum(steps[k]["gas"] for k, _ in LOCAL_PATH) * report["fee_per_gas_wei"],
        "count": len(steps),
    }


def write_local(out, report):
    """Called only after all lifecycle assertions have passed."""
    steps = {s["name"]: s for s in report["steps"]}
    price = report["fee_per_gas_wei"]
    rows = []
    total = 0
    for key, name in LOCAL_PATH:
        s = steps[key]
        amount = s["after"]["receiver_wei"] - s["before"]["receiver_wei"]
        fee = s["gas"] * price
        total += fee
        rows.append(
            (name, eth(amount), f"{s['gas']:,}", f"{fee:,}", eth(s["after"]["balance_wei"]))
        )
    history = table(("步骤", "到账 ETH", "Gas", "费用 wei", "付款方余额 ETH"), rows)
    controls = table(
        ("独立对照", "自检失败并回滚后", "迁移成功后"),
        [
            ("旧密钥普通交易", "到账", "拒绝"),
            ("旧密钥帧交易", "到账", "拒绝"),
            ("旧密钥请求撤销委托", "委托清除", "委托保留"),
            ("新密钥转账", "拒绝", "到账"),
            ("无关新密钥转账", "未执行", "拒绝"),
        ],
    )
    transfer = steps["pq_transfer"]
    amount = eth(report["amount_wei"])
    location = {
        "INVITED_SERVER": "邀请测试 · 测试服务器沙盒",
        "LOCAL_PREVIEW": "本机预览 · 沙盒链",
    }.get(report.get("executionHost"), "本地链")
    body = f"""
<h2>成功路径的资金变化</h2>
<p>初始余额 {eth(steps["old_transfer"]["before"]["balance_wei"])} 测试 ETH。
两笔转账共到账 {eth(transfer["after"]["receiver_wei"])} 测试 ETH。</p>
{history}
<p>以上五步合计 <strong>{total:,} wei</strong>，按每单位 Gas {price} wei 计算。
独立对照的费用另计。</p>
<h2>迁移后，谁还能操作账户？</h2>
{controls}
<p>故意省略自检所需的证明后，权限和存储回滚，仍消耗 {steps["atomic_rollback"]["gas"]:,} Gas。
撤销委托以账户代码是否清除为准。每项对照都从对应的分支起点单独执行。</p>
<h2>转账凭据</h2>
<p>沙盒收款地址 <code>{escape(report["recipient"])}</code><br>
新密钥交易哈希 <code>{escape(transfer["transaction_hash"])}</code></p>"""
    return write_page(
        out,
        report,
        f"临时测试账户 · {location} {report['chain']}",
        f"迁移通过，新密钥已转出 {amount} 测试 ETH",
        f"同一地址从 ECDSA 切换到 leanSPHINCS。旧密钥的两种转账均被拒绝，"
        f"撤销委托请求未改变权限。共核验 {len(steps)} 步，包含预期失败的对照。",
        body,
        passed=True,
    )


def snapshot_passed(report):
    return (
        report["migration"]["status"] == "SUCCESS"
        and report["small_probe"]["status"] == "SUCCESS"
        and report["native_probe"]["status"] == "INSUFFICIENT_TRANSFER_BALANCE"
        and not report["post_migration_views"]["mismatched"]
    )


STATUS = {
    "SUCCESS": "成功",
    "REJECTED": "被拒绝",
    "NOT_RUN": "未执行",
    "INSUFFICIENT_TRANSFER_BALANCE": "余额不足",
    "INSUFFICIENT_AFTER_GAS_RESERVATION": "预留 Gas 后余额不足",
    "INSUFFICIENT_GAS_FUNDS": "Gas 预算不足",
    "FRAME_GAS_LIMIT_REACHED": "执行帧耗尽 Gas",
    "FRAME_FAILED": "执行帧失败",
}


def view_results(views):
    if views is None:
        return "<p>迁移未成功，未执行迁移后查询。</p>"
    rows = []
    for check in views["checks"]:
        status = {"MATCH": "一致", "MISMATCH": "不一致"}.get(check["status"], "未验证")
        balance = check.get("balance_check", {}).get("balance_raw")
        rows.append((check["label"], status, balance if status == "一致" and balance else "—"))
    return f"""
<p>与迁移前的区块记录对照，{views["matched"]} 项一致，{views["mismatched"]} 项不一致，
{views["unverified"]} 项未验证。只覆盖清单内的查询，未自动发现全部资产。</p>
<details><summary>查看 {len(rows)} 项查询结果</summary>
{table(("查询", "结果", "balanceOf 原始整数"), rows)}
<p>余额未按代币精度换算。横线表示没有可展示的余额，不能视为零。</p></details>"""


def write_snapshot(out, report):
    passed = snapshot_passed(report)
    migration = report["migration"]
    rows, hashes = [], []
    for key, name in (
        ("migration", "迁移"),
        ("small_probe", "小额试转"),
        ("native_probe", "大额试转"),
    ):
        step = report[key]
        status = STATUS[step["status"]]
        if step["status"] == "NOT_RUN":
            rows.append((name, "—", status, "—", "—"))
            continue
        rows.append(
            (
                name,
                eth(step.get("amount_wei", 0)),
                status,
                eth(step.get("receiver_delta_wei", 0)),
                f"{step['fee_wei']:,}",
            )
        )
        if step.get("receipt"):
            hashes.append(f"{name} <code>{escape(step['receipt']['transactionHash'])}</code>")
    title = "条件迁移成功，小额到账，大额余额不足" if passed else "预演未通过，请核对分项结果"
    body = f"""
<h2>原生 ETH 转账</h2>
<p>快照余额 {eth(report["initial"]["balance_wei"])} ETH，
迁移步骤后余额 {eth(migration["after"]["balance_wei"])} ETH。未补充资金。</p>
{table(("项目", "尝试 ETH", "结果", "到账 ETH", "费用 wei"), rows)}
<p>两次试转各自从同一迁移后状态开始，费用不能累加。执行失败也可能扣费。
每单位 Gas 按快照区块的 {report["base_fee_per_gas_wei"]:,} wei 计算，优先费为零。</p>
<h2>迁移后的合约只读查询</h2>
{view_results(report["post_migration_views"])}
<h2>本地执行凭据</h2>
<p>本地收款地址 <code>{escape(report["local_recipient"])}</code><br>{"<br>".join(hashes)}</p>"""
    write_page(
        out,
        report,
        f"以太坊主网快照 · 区块 {report['block']}",
        title,
        "仅在本地假设旧密钥已授权，未验证原地址签名。使用临时 leanSPHINCS 密钥，"
        "未模拟部署和初始委托费用。链上账户没有变化。",
        body,
        passed=passed,
    )
