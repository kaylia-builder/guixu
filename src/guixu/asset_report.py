"""Translate verified asset records into the same rows for the page and downloads."""

from . import assets
from .discovery import ZERO
from .fork_plan import USDC
from .protocol import qty

LABELS = {
    "direct": "转移",
    "rollback": "转移回滚",
    "use": "代入授权方",
    "revoke": "撤销",
    "denied": "撤销后使用",
    "revokeRollback": "撤销回滚",
    "restoredUse": "撤销回滚后使用",
}


def units(value, decimals):
    """Keep uint256 values exact. An absent decimals() cannot imply 18 places."""
    n = int(value)
    if decimals is None or not 0 <= int(decimals) <= 255:
        return f"{n} 最小单位"
    places = int(decimals)
    if not places:
        return str(n)
    whole, fraction = divmod(n, 10**places)
    return f"{whole}.{fraction:0{places}d}".rstrip("0").rstrip(".")


def operation_status(name, op):
    status = op.get("status")
    if status == "REMAINING_GRANT":
        return "仍有授权"
    if name == "denied":
        return (
            "按预期拒绝"
            if status == "EXPECTED_DENIAL" and op.get("error") == "Revert"
            else "未知"
        )
    if status in ("REVERTED", "RETURNED_FALSE", "FAILED", "INSUFFICIENT_GAS_FUNDS"):
        return "失败"
    if status in ("SETTLED", "ROLLED_BACK"):
        return "条件模拟"
    return "未执行" if status == "NOT_RUN" else "未知"


def receipt_text(op):
    receipt = op.get("receipt")
    if not receipt:
        return "无交易回执"
    frames = "/".join(str(qty(x["status"])) for x in receipt["frameReceipts"])
    return f"回执帧 {frames} · {receipt['transactionHash']}"


def normalized(record, checks):
    """Yield the proven view even if the initial ETH switch failed or hasn't run."""
    inventory = record.get("inventory") or {}
    results = record.get("assetResults", [])
    verified = inventory.get("verified", [])
    legacy = record.get("source") == "PUBLIC_PROOFS"
    nft = legacy and "tokenId" in record
    weth = record.get("assets", {}).get("WETH", {})
    # These standalone proof runners predate the common operation status field.
    if legacy:
        ops = record if nft else weth
        before = record["before"] if nft else ops["direct"]["before"]
        item = (
            {
                "standard": "ERC-721",
                "contract": record["collection"],
                "tokenId": str(record["tokenId"]),
                "symbol": "BAYC",
                "permission": "all",
                "operator": record["operatorAddress"],
            }
            if nft
            else {
                "standard": "ERC-20",
                "contract": assets.WETH,
                "tokenId": None,
                "symbol": "WETH",
                "permission": "allowance",
                "operator": record["spender"],
            }
        )
        actions = {}
        for key in LABELS:
            op = ops[key]
            status = (
                "EXPECTED_DENIAL"
                if key == "denied" and op.get("error") == "Revert"
                else "ROLLED_BACK"
                if key.lower().endswith("rollback")
                else "SETTLED"
            )
            actions[key] = dict(op, status=op.get("status", status))
        yield "asset", item, before, actions, True
        return
    # Primary queries can prove an allowance even if the asset had no transfer trial.
    for symbol, contract in [("WETH", assets.WETH), ("USDC", USDC[1])]:
        baseline = weth if symbol == "WETH" else {}
        if symbol not in checks and "direct" not in baseline:
            continue
        related = [v for v in verified if v["item"]["contract"] == contract]
        if any(v["item"]["operator"] == assets.PERMIT2 for v in related):
            continue
        if related and not baseline and not checks.get(symbol + " Permit2"):
            continue
        item = {
            "standard": "ERC-20",
            "contract": contract,
            "tokenId": None,
            "symbol": symbol,
            "permission": "allowance",
            "operator": assets.PERMIT2,
        }
        before = dict(baseline.get("snapshot", baseline.get("direct", {}).get("before", {})))
        for k, label in [
            ("sender", symbol),
            ("approval", symbol + " Permit2"),
            ("decimals", symbol + " decimals"),
        ]:
            if label in checks:
                value = str(checks[label])
                if k in before and before[k] != value:
                    raise ValueError("asset view differs from the base query")
                before[k] = value
        ops = {k: v for k, v in baseline.items() if k in LABELS}
        if not ops and baseline.get("status") in (
            "UNKNOWN",
            "FAILED",
            "INSUFFICIENT_GAS_FUNDS",
        ):
            ops["direct"] = baseline
        yield (
            "asset" if symbol == "WETH" else "usdc",
            item,
            before,
            ops,
            bool(record.get("views")),
        )
    for index, row in enumerate(verified):
        result = results[index] if index < len(results) else {}
        expected = row["before"]
        if row["item"]["contract"] in record.get("sandboxFunding", {}).get("tokens", {}):
            if expected["sender"] != "0" or row["item"]["standard"] != "ERC-20":
                raise ValueError("unexpected sandbox balance")
            expected = dict(expected, sender="1")
        if result and (
            result["item"] != row["item"]
            or result["before"] != expected
            or result["afterMigration"] != expected
        ):
            raise ValueError("asset result differs from its verified snapshot")
        yield (
            f"token.{index}",
            row["item"],
            row["before"],
            result.get("operations", {}),
            bool(result),
        )


def balance_text(item, view):
    if "sender" not in view or (item["standard"] != "ERC-20" and item["tokenId"] is None):
        return "持仓未知"
    if item["standard"] == "ERC-20":
        value = units(view["sender"], view.get("decimals"))
        return value + " " + item["symbol"] if "最小单位" not in value else value
    return (
        f"系列共 {view['sender']} 枚"
        if item["standard"] == "ERC-721"
        else f"{view['sender']} 份"
    )


def permission_text(item, view):
    if item["permission"] == "allowance" and "approval" in view:
        value = int(view["approval"])
        if value == 2**256 - 1:
            return "无限额度（uint256 最大值）"
        return "额度 " + balance_text(item, dict(view, sender=value))
    if item["permission"] == "single":
        return "单枚授权" + ("，另有全系列授权" if view.get("operator") == "1" else "")
    if item["permission"] == "all":
        return "全系列授权"
    return "未核验其他授权"


def state_text(v):
    parts = []
    for key, label in [
        ("sender", "持有人"),
        ("receiver", "接收方"),
        ("owner", "所有人"),
        ("approval", "额度"),
        ("approved", "单枚授权"),
        ("operator", "全系列授权"),
    ]:
        if key not in v:
            continue
        value = v[key]
        if key == "approved" and value == ZERO:
            value = "无"
        if key == "operator":
            value = "有效" if int(value) else "无"
        parts.append(f"{label} {value}")
    return "，".join(parts)


def describe_operation(key, op, item, before):
    status = operation_status(key, op)
    if status in ("失败", "未知", "仍有授权"):
        if op.get("status") == "REVERTED":
            text = (
                "转移回退，余额不足，资产未变。"
                if key == "direct"
                and item["contract"] == assets.WETH
                and before.get("sender") == "0"
                else "合约调用回退，资产和权限未变，具体原因未确认。"
            )
        elif op.get("status") == "RETURNED_FALSE":
            text = "本地调用返回 false，签名交易虽有成功帧，资产和权限未变。"
        elif op.get("status") == "INSUFFICIENT_GAS_FUNDS":
            text = "可用 ETH 不足以预留手续费。"
        else:
            text = op.get("reason", "未取得可核验的结果。")
    elif key == "denied":
        text = "撤销后按预期拒绝，资产与授权未变。"
    elif op.get("status") == "ROLLED_BACK":
        text = "故意限制末帧执行额度，资产与权限已恢复，仍结算费用并消耗 nonce。"
    elif key == "revoke":
        text = "指定授权已撤销，其他权限需要另行检查。"
    else:
        amount = (
            balance_text(item, dict(before, sender="1"))
            if item["standard"] == "ERC-20"
            else f"#{item['tokenId']} × 1"
        )
        text = f"持有人转出 {amount}，接收方等额增加。"
    if key == "revoke" and op.get("status") in ("REVERTED", "RETURNED_FALSE"):
        text += "本次模拟中授权仍有效，未执行撤销后使用测试。"
    return status, text


def render_assets(record, checks, add, fee, risk):
    positions = []
    for key, item, view, ops, switched in normalized(record, checks):
        name = item["symbol"]
        if item["tokenId"] is not None:
            name += f" #{item['tokenId']}"
        contract = item["contract"]
        if item["symbol"] == item["standard"]:
            name += f" · {contract[:6]}…{contract[-4:]}"
        group = name
        if any(p["group"] == group for p in positions):
            group += f" · 第 {len(positions) + 1} 组"
        permission = permission_text(item, view)
        balance = balance_text(item, view)
        active = bool(int(view.get("approval", 0))) or item["permission"] in ("single", "all")
        direct = ops.get("direct", {"status": "NOT_RUN"})
        position = {
            **item,
            "name": name,
            "group": group,
            "permission": permission,
            "balance": balance,
            "transfer": operation_status("direct", direct),
            "activeGrant": active,
            "actions": {k: operation_status(k, v) for k, v in ops.items()},
        }
        positions.append(position)
        add(
            group,
            "快照起点",
            "已验证",
            balance + " · " + item["standard"] + " · " + item["contract"],
        )
        add(
            group,
            "原始值",
            "已验证",
            state_text(view)
            + {
                "ERC-20": "。代币数量和额度按最小单位记录。",
                "ERC-721": "。余额为持有的系列总数。",
                "ERC-1155": "。",
            }[item["standard"]],
        )
        if item["operator"]:
            who = ("Permit2 · " if item["operator"] == assets.PERMIT2 else "") + item[
                "operator"
            ]
            add(
                group,
                "授权对象",
                "已验证"
                if "approval" in view or item["permission"] in ("single", "all")
                else "未知",
                permission + " · " + who,
            )
        if active:
            risk(
                "ACTIVE_GRANT",
                name + " 有效授权",
                permission
                + "，核对授权对象 "
                + item["operator"]
                + " 是否仍需使用。沙盒撤销不会更新链上授权。",
                "已验证",
            )
        if contract in record.get("sandboxFunding", {}).get("tokens", {}):
            add(group, "沙盒注入", "条件模拟", "+1 最小单位")
        if switched:
            add(
                group,
                "条件切换后",
                "条件模拟",
                "余额和权限与沙盒起点一致。",
            )
        if "direct" not in ops:
            add(
                group,
                "转移",
                "未执行",
                "缺少已核验的持有编号，未测试转移和代入授权方使用。"
                if item["standard"] != "ERC-20" and item["tokenId"] is None
                else "未进入转移分支，不能判断能否到账。",
            )
        if view.get("approval") == "0":
            add(group, "撤销", "未执行", "所查额度为零，没有可撤销的额度。")
        if ops and "use" in ops:
            add(
                group,
                "调用假设",
                "条件模拟",
                "只在资产合约中代入授权方。未验证对方是否能发起调用、Permit2 签名、交易入口或市场订单。",
            )
        for branch, label in LABELS.items():
            if branch not in ops:
                continue
            op = ops[branch]
            status, text = describe_operation(branch, op, item, view)
            detail = text
            if op.get("after"):
                detail += "操作后原始值为" + state_text(op["after"]) + "。"
            add(group, label, status, detail, receipt_text(op))
            fee(key + "." + branch, group + " · " + label, op)
            if status in ("失败", "仍有授权", "未知"):
                risk(
                    "ASSET_INCOMPLETE",
                    group + " · " + label,
                    text.rstrip("。") + f"。请单独核对合约 {contract} 及其权限。",
                    status,
                )
    return positions
