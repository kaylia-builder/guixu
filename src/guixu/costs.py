"""Separate settled branch charges from the independent local wallet reference."""

from .reports import eth

# Reproduced against migration.run() in test_cost_calibration_tracks_the_checked_eels_wallet.
# These are receipt gas amounts for the pinned ephemeral wallet, never a network quote.
REFERENCE_REVISION = "58942c65b3f1e13b4fc513d5a0b0ab22455ae252"
REFERENCE_STEPS = {
    "deployment": "deploy_wallet",
    "delegation": "delegate",
    "migration": "migrate",
    "followup": "pq_transfer",
}
REFERENCE_GAS = {
    "deployment": 689952,
    "delegation": 58006,
    "migration": 965216,
    "followup": 385568,
}
STAGES = {
    "deployment": "部署测试钱包",
    "delegation": "初始委托",
    "migration": "切换与自检",
    "followup": "后续 ETH 转账",
}


def cost(op):
    status = op.get("status", "UNKNOWN")
    budget = op.get("gas_budget_wei")
    available = op.get("before", {}).get("balance_wei", op.get("available_wei"))
    charged = None
    gas = None
    if op.get("receipt"):
        charged = str(op["fee_wei"])
        status = "SIMULATED"
        gas = int(op["receipt"]["cumulativeGasUsed"], 16)
    elif status == "REJECTED" and op.get("fee_wei") in (0, "0"):
        charged = "0"
    elif op.get("mode") == "LOCAL_CALLER_ASSUMPTION":
        status = "CALL_ONLY"
    amount = int(op.get("amount_wei", 0))
    gap = None
    if budget is not None and available is not None:
        gap = str(max(0, int(budget) + amount - int(available)))
    return {
        "status": status,
        "chargedWei": charged,
        "gasUsed": gas,
        "budgetWei": None if budget is None else str(budget),
        "availableWei": None if available is None else str(available),
        "shortfallWei": gap,
        "principalWei": str(amount) if budget is not None else None,
        "estimatedWei": None,
    }


def reference(price, balance):
    """Estimate setup in sequence. A subsequent conditional run still uses the original ETH."""
    costs = {}
    preceding = 0
    for key, gas in REFERENCE_GAS.items():
        available = max(0, balance - preceding)
        fee = gas * price
        costs[key] = {
            **cost({}),
            "status": "REFERENCE",
            "referenceGas": gas,
            "referenceStep": REFERENCE_STEPS[key],
            "estimatedWei": str(fee),
            "estimatedAvailableWei": str(available),
            "estimatedShortfallWei": str(max(0, fee - available)),
        }
        if key == "delegation":
            setup = preceding + fee
        preceding += fee
    return {
        "engine": "EELS Bogota",
        "chain": 31337,
        "revision": REFERENCE_REVISION,
        "baseFeeWei": str(price),
        "priorityFeeWei": "0",
        "setupWei": str(setup),
        "setupShortfallWei": str(max(0, setup - balance)),
        "scenario": "本地测试钱包自付，按固定区块基础费，优先费为零。参考缺口仅计手续费，不计本金或预留上限。",
    }, costs


def fee_text(f):
    if f["status"] == "REFERENCE":
        text = f"参考 {eth(int(f['estimatedWei']))} ETH（{f['referenceGas']} gas），本次未扣费。参考手续费缺口 {f['estimatedShortfallWei']} wei。"
        return "参考估算", text
    if f["status"] == "CALL_ONLY":
        return "未计费", "仅代入调用者执行合约，没有签名交易或可结算的回执。"
    if f["status"] == "REJECTED":
        badge, info = "失败", "交易被拒绝，未生成回执，扣费 0 wei。"
    elif f["chargedWei"] is not None:
        charge = f["chargedWei"]
        badge, info = (
            "条件模拟",
            f"本地扣费 {eth(int(charge))} ETH（{charge} wei，{f['gasUsed']} gas）。",
        )
    elif f["status"] == "INSUFFICIENT_GAS_FUNDS":
        badge, info = "失败", "手续费预算不足，未提交本地交易。"
    else:
        badge, info = "未知", "无可核验回执，费用未知。"
    if f["budgetWei"] is not None:
        info += f"预留 {f['budgetWei']} wei"
        if int(f["principalWei"]):
            info += f"，计划转出 {eth(int(f['principalWei']))} ETH"
        if f["shortfallWei"] is not None:
            info += f"，分支起点资金缺口 {f['shortfallWei']} wei"
        info += "。"
    return badge, info
