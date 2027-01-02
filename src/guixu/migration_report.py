"""Build one portable, balance-free migration report from checked EELS results."""

from decimal import Decimal

from . import costs, migration
from .protocol import qty

TITLES = {
    "SUCCESS": "🟢 条件迁移成功",
    "LIMITED": "🟡 迁移成功，部分功能受限",
    "FAILED": "🔴 迁移模拟失败",
    "UNKNOWN": "⚪ 当前无法判断或暂不支持",
}
PROTOCOLS = [
    ["EIP-1186", "账户与存储状态证明"],
    ["EIP-1898", "固定区块状态"],
    ["EIP-7702", "账户代码委托"],
    ["EIP-7851", "账户控制权限切换"],
    ["EIP-8141", "帧交易与原子迁移"],
]
PASS = "✅ 通过"
SKIP = "未执行"
FAILED = "❌ 未通过"
SHORT = "⚠️ 余额不足"
LOW_GAS = "⚠️ 手续费预留不足"
RESERVED = "⚠️ 预留手续费后余额不足"
SWITCHED = "假设旧密钥已授权，实验钱包在账户副本上完成了抗量子密钥切换，地址保持不变。"
TRANSFER_SHORTFALLS = {
    "INSUFFICIENT_TRANSFER_BALANCE": "本金不足",
    "INSUFFICIENT_AFTER_GAS_RESERVATION": "预留手续费后余额不足",
}


def outcome(step):
    if not step:
        return None
    if step.get("gas_status") == "INSUFFICIENT_GAS_FUNDS":
        return step["gas_status"]
    return step["status"]


def result(step):
    return {
        None: SKIP,
        "SUCCESS": PASS,
        "INSUFFICIENT_GAS_FUNDS": LOW_GAS,
        "INSUFFICIENT_TRANSFER_BALANCE": SHORT,
        "INSUFFICIENT_AFTER_GAS_RESERVATION": RESERVED,
    }.get(outcome(step), FAILED)


def verdict(original, funded, problem):
    if problem:
        return "UNKNOWN", problem
    switch = outcome(original.get("migration"))
    if switch == "INSUFFICIENT_GAS_FUNDS":
        return "FAILED", "原余额不足以预留密钥切换手续费，沙盒拒绝了本次迁移交易。"
    if switch in ("REJECTED", "FRAME_GAS_LIMIT_REACHED", "FRAME_FAILED"):
        return "FAILED", "沙盒中的密钥切换或自检未通过，无法确认新密钥已取得控制权。"
    small = outcome(original.get("small_probe"))
    large = outcome(original.get("native_probe"))
    if switch != "SUCCESS" or "rollback" not in original or not small or not large:
        return "UNKNOWN", "迁移、回滚或试转的回执不完整，无法确认预演结果。请重新预演。"
    if small == large == "SUCCESS":
        return (
            "SUCCESS",
            SWITCHED + "使用原余额，新密钥试转的 0.00001 ETH 和 0.01 ETH 分别到账。",
        )
    # Only the larger probe may rely on a separate, verified funding control.
    # A rejected transaction or an execution failure is not a transfer shortfall.
    if (
        small == "SUCCESS"
        and large in TRANSFER_SHORTFALLS
        and outcome(funded.get("native_probe")) == "SUCCESS"
    ):
        return "SUCCESS", (
            SWITCHED + "使用原余额，新密钥试转的 0.00001 ETH 已到账。"
            f"0.01 ETH 因{TRANSFER_SHORTFALLS[large]}，仅在补充测试资金的独立副本上到账。"
        )
    if small == large == "INSUFFICIENT_GAS_FUNDS":
        return "LIMITED", (
            "密钥切换和自检通过。原余额不足以预留试转手续费，两档试转均未进入新密钥签名验证。"
        )
    if {small, large} & {"INSUFFICIENT_GAS_FUNDS", "INSUFFICIENT_AFTER_GAS_RESERVATION"}:
        return "LIMITED", "模拟密钥切换成功。按原余额预留手续费后，部分 ETH 试转无法完成。"
    if "INSUFFICIENT_TRANSFER_BALANCE" in (small, large):
        return "LIMITED", "模拟密钥切换成功。部分试转本金不足，尚未证实两档转账均可完成。"
    return "LIMITED", "模拟密钥切换成功。部分新密钥试转未能到账，请查看验证结果。"


def summary(step):
    """Allowlist portable receipt fields. Never include sender balances or raw proofs."""
    rec = step["receipt"] or {}
    item = {
        "status": step["status"],
        "funding": step["funding"],
        "gasUsed": step["gas_used"],
        "fee_wei": step["fee_wei"],
        "gas_budget_wei": step["gas_budget_wei"],
        "amount_wei": step["amount_wei"],
        "received_wei": step.get("receiver_delta_wei"),
        "stateRoot": step["state_root"],
        "transactionHash": rec.get("transactionHash"),
        "frames": [
            {
                "status": f["status"],
                "gasUsed": qty(f["gasUsed"]),
                "stateGasUsed": qty(f["stateGasUsed"]),
            }
            for f in rec.get("frameReceipts", [])
        ],
    }
    before, after = step["before"], step["after"]
    item.update(
        nonceBefore=str(before["nonce"]),
        nonceAfter=str(after["nonce"]),
        codeBefore=before["code"][:8],
        codeAfter=after["code"][:8],
    )
    return item


def trace(steps):
    evidence = {key: summary(step) for key, step in steps.items()}
    if "rollback" in steps:
        rb = steps["rollback"]
        evidence["rollback"]["restored"] = all(
            rb["before"][k] == rb["after"][k] for k in ("code", "storage")
        )
    return evidence


def section(title, headers, rows, *notes):
    return {"title": title, "headers": headers, "rows": rows, "notes": [s for s in notes if s]}


def costs_table(info, original):
    price = info["base_fee_wei"]
    rows = []
    for label, key in [
        ("钱包部署（参考）", "deployment"),
        ("初始委托（参考）", "delegation"),
        ("密钥切换与自检", "migration"),
        ("迁移后小额转账", "small_probe"),
    ]:
        if key in ("deployment", "delegation"):
            gas = costs.REFERENCE_GAS[key] if original else None
        else:
            step = original.get(key)
            gas = step["gas_used"] if step and step["receipt"] else None
        if gas is None:
            rows.append([label, "—", "未结算" if key in original else "未估算"])
        else:
            fee = Decimal(gas * price) / 10**18
            rows.append(
                [
                    label,
                    f"{gas:,}",
                    f"{fee:.8f} ETH" if fee >= Decimal("0.00000001") else "<0.00000001 ETH",
                ]
            )
    notice = {
        PASS: "当前快照余额足以支付模拟密钥切换费用。",
        LOW_GAS: "原余额不足以预留切换手续费。补款对照的费用单独计算。",
    }.get(result(original.get("migration")), "未确认切换成功。这里只列出可核验的费用。")
    return section(
        "迁移费用",
        ["操作", "Gas 消耗", "预估费用"],
        rows,
        notice,
        "费用按照快照区块的基础 Gas 价格计算。实际主网迁移成本仍取决于最终协议和网络情况。"
        if original
        else None,
    )


def validation(info, original, funded):
    missing = info.get("incomplete")

    def check(name, value):
        return "未确认" if missing in (name, "worker") else value

    small, large = (original.get(name) for name in ("small_probe", "native_probe"))
    signed = any(step and step["frames"][:2] == ["0x1", "0x1"] for step in (small, large))
    signature = PASS if signed else "未确认" if small else SKIP
    extra = result(funded.get("native_probe"))
    if extra == SKIP and result(large) == PASS and result(small) == PASS:
        extra = "无需补充"
    imported = bool(info["proof"] and info["proof"]["localRoot"])
    switched = check("migration", result(original.get("migration")))
    checks = [
        ["账户状态复制与核验", PASS if imported else "未完成"],
        ["抗量子密钥切换", switched],
        ["新密钥签名验证", check("small_probe", signature)],
        [
            "原地址保持不变",
            PASS if switched == PASS else "未确认" if original or missing else SKIP,
        ],
        ["小额 ETH 转账", check("small_probe", result(small))],
        ["0.01 ETH 转账", check("native_probe", result(large))],
        ["补充测试资金后转账", check("funded", extra)],
        ["迁移失败回滚", check("rollback", PASS if "rollback" in original else SKIP)],
    ]
    notes = []
    if missing == "funded":
        notes.append("补充测试资金的对照中断，未能确认转账是否到账。原余额下的结果已保留。")
    elif result(large) in (SHORT, RESERVED) and result(small) == PASS and extra == PASS:
        notes.append("原余额下新密钥签名验证通过。0.01 ETH 仅在独立副本补充测试资金后到账。")
    elif funded:
        notes.append(
            "「补充测试资金后转账」只记录独立副本的 0.01 ETH 试转。其余各项均使用原余额。"
        )
    elif original and (
        result(small) in (SHORT, RESERVED, LOW_GAS)
        or result(large) in (SHORT, RESERVED, LOW_GAS)
        or switched == LOW_GAS
    ):
        notes.append("原余额下的操作受到资金限制。未能核实补充测试资金后的结果。")
    if small and large:
        notes.append("两档试转从切换后的同一状态独立执行，无法据此判断能否连续转账。")
    if "rollback" in original:
        notes.append("故障回滚将账户恢复到已委托状态，存储复原，手续费照扣，交易序号仍增加。")
    return section("迁移验证结果", ["验证项目", "结果"], checks, *notes)


def build(info, original, funded, problem):
    status, text = verdict(original, funded, problem)
    switched = outcome(original.get("migration")) == "SUCCESS"
    eligible = info["eligible"]
    address = info["address"]
    block = info["block"]
    unknown = "未确认" if original or info.get("incomplete") else SKIP
    identity = section(
        "账户信息",
        ["项目", "内容"],
        [
            ["账户地址", address],
            ["所属网络", "Ethereum Mainnet"],
            ["账户类型", info["kind"]],
            ["快照区块", f"{block:,}" if block else "未核实"],
            ["预演时间", info["time"][:10]],
            ["迁移方案", "ECDSA → leanSPHINCS" if eligible else "暂未应用"],
        ],
    )
    comparison = section(
        "迁移前后对比",
        ["检查项", "迁移前", "模拟迁移后"],
        [
            ["钱包地址", address, "保持不变" if switched else unknown],
            [
                "签名机制",
                "ECDSA" if eligible else "未核实",
                "leanSPHINCS" if switched else unknown,
            ],
            [
                "账户控制方式",
                "原生密钥" if eligible else "未核实",
                "委托钱包代码" if switched else unknown,
            ],
            [
                "新密钥控制能力",
                "未启用" if eligible else "未核实",
                "✅ 切换时自检通过" if switched else unknown,
            ],
            [
                "原生 ECDSA 权限",
                "启用" if eligible else "未核实",
                "模拟禁用" if switched else unknown,
            ],
        ],
    )
    advice = {
        "SUCCESS": "该账户在当前实验规则下具备条件迁移能力。正式迁移前，仍需确认真实授权、最终协议及应用兼容性。",
        "LIMITED": "请核对原余额下未完成的操作和对应原因。补充测试资金的结果仅作对照。",
        "FAILED": "请先核对失败步骤。补充测试资金无法改变原余额下的迁移结果。",
        "UNKNOWN": text,
    }[status]
    risks = section(
        "风险与建议",
        ["风险项目", "评估结果"],
        [
            ["地址变化", "本次预演未发生" if switched else "未确认"],
            [
                "新密钥无法使用",
                "本次预演未发现"
                if status == "SUCCESS"
                else "部分试转受限"
                if status == "LIMITED"
                else "未确认",
            ],
            ["迁移中断", "已验证权限和存储回滚" if "rollback" in original else "未确认"],
            ["旧密钥真实失效", "尚未验证"],
            ["DeFi 及其他应用兼容性", "本次未检测"],
            ["主网实际迁移成功率", "尚无充分数据"],
        ],
        advice,
        "请勿依据本次预演结果进行充值、转账或签名。",
    )
    technical = section(
        "技术依据",
        ["协议", "用途"],
        PROTOCOLS,
        "执行环境为 EELS Bogota，沙盒链 ID 为 31337。"
        if original
        else "预演目标环境为 EELS Bogota，沙盒链 ID 为 31337。",
        "EIP-7851、EIP-8141 目前仍为草案。所有结论仅适用于本次快照及实验规则。",
        "只核验输入地址自身。区块头与最终性依赖数据源，未独立验证主网共识。初始委托与旧密钥授权仅为假设。",
    )
    return {
        **info,
        "schema": "guixu.migration.v1",
        "status": status,
        "title": TITLES[status],
        "conclusion": text,
        "notice": "真实钱包授权和应用兼容性尚未验证。本次预演未改变真实账户状态，未消耗真实资产。",
        "assumedAuthorization": True,
        "engine": "EELS Bogota",
        "revision": migration.REVISION,
        "original": trace(original),
        "funded": trace(funded),
        "sections": [
            identity,
            comparison,
            validation(info, original, funded),
            costs_table(info, original),
            risks,
            technical,
        ],
    }
