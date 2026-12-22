"""Render the two offline JSON records into a self-contained local review."""

import json
import os
from html import escape
from pathlib import Path

folder = Path(os.environ.get("GUIXU_OUTPUT", ".guixu/acceptance"))
parts = [
    """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>归墟 · P1.5 公开样本复核</title>
<style>
body{background:#f4f6f3;color:#142e31;font:16px/1.65 system-ui;margin:auto;max-width:920px;padding:4vw}
section{background:white;padding:3%;border:1px solid #d5dfda;border-radius:15px;margin:24px 0}
small,summary{color:#006855;font-weight:650}h1,h2{line-height:1.25}code,pre{overflow-wrap:anywhere;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:10px 5px;text-align:left;border-bottom:1px solid #dae4df}
summary{cursor:pointer}details{margin:15px 0}article{overflow:auto}p{max-width:75ch;overflow-wrap:anywhere}
</style>
<small>GUIXU　/　P1.5　/　公开快照 · 待复核</small>
<h1>资产与授权预演</h1>
<p>两份公开快照来自 PublicNode，未独立验证共识。仅本地链 31337，假设旧密钥授权，临时密钥签名，未补款或广播。每组独立分支从同一切换后状态开始，费用不能累加。</p>
<p>持有人分支有本地交易回执。授权方测试只在资产合约内代入调用者地址，不验证能否实际发起市场订单或控制该地址，也没有交易回执。</p>"""
]
for file, nft in [("public-nft", True), ("public-allowance", False)]:
    text = (folder / (file + ".json")).read_text()
    data = json.loads(text)
    ops = data if nft else data["assets"]["WETH"]
    title = "BAYC #518" if nft else "WETH9"
    before = data["before"] if nft else ops["use"]["before"]

    def compact(state, is_nft=nft):
        power = state["operator" if is_nft else "approval"]
        if is_nft:
            power = "已授权" if power else "已撤销"
        elif int(power) == 2**256 - 1:
            power = "无限"
        return f"{state['sender']} / {state['receiver']} · {power}"

    parts.append(f"<section><small>ETHEREUM　/　区块 {data['block']}</small><h2>{title}</h2>")
    parts.append(
        "<p>"
        + (
            "持有人原有全系列授权，单枚授权地址为零。转移后原持有人的全系列授权仍保留。"
            if nft
            else "单位为 WETH 最小单位。原额度为 uint256 最大值，使用 1 单位后保持无限。"
        )
        + "</p>"
    )
    parts.append(f"<p>起点（转出方 / 接收方 · 授权）　{compact(before)}</p>")
    parts.append(
        "<article><table><tr><th>持有人操作</th><th>操作后余额与权限</th><th>回执帧</th><th>费用 wei</th></tr>"
    )
    for name, label in [
        ("direct", "转移"),
        ("rollback", "转移回滚"),
        ("revoke", "撤销"),
        ("revokeRollback", "撤销回滚"),
    ]:
        item = ops[name]
        frames = " / ".join(str(int(f["status"], 16)) for f in item["receipt"]["frameReceipts"])
        parts.append(
            f"<tr><td>{label}</td><td>{escape(compact(item['after']))}</td><td>{frames}</td><td>{int(item['fee_wei'])}</td></tr>"
        )
    parts.append(
        "</table></article><p>帧 1 表示成功，0 表示故意限制末帧导致失败。失败时资产和权限恢复，手续费和 nonce 仍结算。</p><h3>代入授权方的调用</h3>"
    )
    for name, label in [("use", "原授权"), ("denied", "撤销后"), ("restoredUse", "撤销回滚后")]:
        r = ops[name]
        outcome = "拒绝，状态未变" if r["error"] == "Revert" else "转移成功"
        parts.append(f"<div>{label}　{outcome}　{escape(compact(r['after']))}</div>")
    for group, rows in data["review"]["groups"].items():
        parts.append(f"<h3>{escape(group)}</h3>")
        for row in rows:
            parts.append(
                "<p><strong>"
                + escape(row["label"])
                + " · "
                + escape(row["status"])
                + "</strong><br>"
                + escape(row["text"])
                + "</p>"
            )
    parts.append(
        "<details><summary>查看状态、回执与假设</summary><pre>"
        + escape(text)
        + "</pre></details></section>"
    )
parts.append("<p>该结果仅覆盖以上两个历史样本，不能证明真实钱包已迁移或旧密钥失效。</p></html>")
(folder / "public-review.html").write_text("".join(parts))
