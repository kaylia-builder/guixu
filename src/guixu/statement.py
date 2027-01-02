"""One evidence-derived view for local account, rehearsal and archived reports."""

from . import costs
from .asset_report import operation_status as operation_status
from .asset_report import receipt_text, render_assets, units
from .assets import RECEIVER
from .costs import cost as cost
from .reports import eth

UNKNOWN = "未知"
VERIFIED = "已验证"
SIM = "条件模拟"
FAILED = "失败"
SKIP = "未执行"
UNSUPPORTED = "未支持"


def exact(value):
    """Serialize quantities without loss in browser JSON readers."""
    if isinstance(value, dict):
        return {
            key: str(v)
            if isinstance(v, int) and (key.endswith("_wei") or key == "nonce")
            else exact(v)
            for key, v in value.items()
        }
    if isinstance(value, list):
        return [exact(v) for v in value]
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        return str(value)
    return value


def proof_scope(alloc):
    return {a: sorted(row["storage"]) for a, row in alloc.items()}


def base_views(r, add):
    checks = r.get("checks", [])

    def number(v):
        return int(v, 16) if isinstance(v, str) and v.startswith("0x") else int(v)

    values = {c["label"]: number(c["value"]) for c in checks}
    for c in checks:
        label = c["label"]
        value = values[label]
        text = f"{value}（原始整数）"
        if label in ("WETH", "USDC", "WETH Permit2", "USDC Permit2"):
            symbol = label.split()[0]
            amount = units(value, values.get(symbol + " decimals"))
            text = (
                f"{amount} {symbol} · {value} 最小单位" if "最小单位" not in amount else amount
            )
        elif label == "Uniswap V3":
            text = f"{value} 个仓位 NFT，未测试流动性操作"
        elif label == "Aave V3 configuration":
            text = f"配置值 {value}，未核对借贷余额"
        elif label.endswith(" decimals"):
            text = f"小数位数 {value}"
        if r.get("views") and "sandboxValue" not in c:
            text += "，切换后相同"
        add("账户与资产", label, VERIFIED, text, c.get("to", c.get("contract")))
    return values


def scope_rows(r, add, risk):
    inv = r.get("inventory") or {}
    historic = r.get("source") in ("PUBLIC_ARCHIVE", "PUBLIC_PROOFS")
    if historic:
        add(
            "发现范围",
            "离线样本",
            VERIFIED,
            (r.get("sampleTitle") or "固定公开证明")
            + "。只复核所附区块和指定调用，未请求当前持仓。",
        )
        risk(
            "HISTORICAL",
            "历史快照",
            "样本只展示当时的状态。判断当前账户前请重新查询主网。",
            "历史数据",
        )
    elif inv.get("status") == "SCOPED":
        scan = inv["scan"]
        contracts = scan["contracts"]
        scope = f"限定 {len(contracts)} 个常用合约" if contracts else "按地址事件筛选"
        summary = f"区块 {scan['firstBlock']} 至 {scan['lastBlock']}，{scope}。共 {scan['queries']} 次查询，失败 {scan['failedQueries']} 次，跳过 {scan['dropped']} 条记录。"
        add(
            "发现范围",
            "近期事件",
            UNKNOWN if scan["status"] != "SCANNED" else "筛选线索",
            summary + " ".join(scan["errors"]),
        )
        add(
            "发现范围",
            "范围上限",
            "筛选线索",
            f"初筛 {inv['screened']} 组候选，最多深入核验 {inv['limit']} 组，已核验 {len(inv['verified'])} 组。因数量限制跳过 {inv['skipped']} 项候选或编号。事件和初筛都不能证明持仓。",
        )
        if inv.get("builtins"):
            add(
                "发现范围",
                "常用合约",
                "筛选线索",
                "、".join(inv["builtins"].values())
                + "。代币检查 Permit2，NFT 检查 Seaport 通道及近期授权对象。ERC-1155 持有编号依赖近期事件。",
            )
        if inv["skipped"] or inv["unknown"] or scan["status"] != "SCANNED":
            risk(
                "SCAN_GAPS",
                "发现范围不完整",
                f"有 {len(inv['unknown'])} 项读取或依赖未确认，{inv['skipped']} 项超出上限。请对照钱包清单及历史授权，遗漏项不能视为零。",
            )
        for gap in inv["unknown"]:
            token_id = " #" + str(gap["tokenId"]) if gap.get("tokenId") is not None else ""
            add(
                "发现范围",
                "未完成核验",
                UNKNOWN,
                gap["contract"] + token_id + " · " + gap["reason"],
            )
    else:
        add("发现范围", "基础核验", SKIP, "没有执行扩展发现，仅覆盖所列账户和基础查询。")
    add(
        "账户与资产",
        "其他资产和授权",
        UNKNOWN,
        "未列出的余额、NFT 编号和授权均未知。未找到记录不能视为零。",
    )
    add(
        "发现范围",
        "范围之外",
        UNSUPPORTED,
        "未穷举全部合约、历史授权或持仓。未验证借贷、赎回、市场订单、跨链或真实签名。",
    )


NATIVE = {
    "migration": "迁移与自检",
    "rollback": "权限回滚对照",
    "small_probe": "试转 0.00001 ETH",
    "native_probe": "试转 0.01 ETH",
    "minimum_probe": "最低试转 1 wei",
}
REASONS = {
    "INSUFFICIENT_GAS_FUNDS": "手续费预算不足",
    "INSUFFICIENT_TRANSFER_BALANCE": "转出本金不足",
    "INSUFFICIENT_AFTER_GAS_RESERVATION": "预留手续费后余额不足",
    "REJECTED": "执行器拒绝",
    "FRAME_FAILED": "执行帧失败",
    "FRAME_GAS_LIMIT_REACHED": "执行额度耗尽",
    "GAS_FEE_CAP_TOO_LOW": "手续费上限不足",
    "NOT_RUN": "未执行",
}


def native_rows(r, add, fee, risk, estimates):
    for key, label in NATIVE.items():
        if key not in r or ("tokenId" in r and key == "rollback"):
            continue
        op = r[key]
        status = op["status"]
        good = status == "SUCCESS"
        rolled = key == "rollback" and status == "FRAME_GAS_LIMIT_REACHED"
        if rolled:
            info = "末帧故意失败，权限与存储已恢复，仍结算费用并消耗 nonce"
        elif good:
            info = "沙盒执行成功"
        else:
            info = REASONS.get(op.get("gas_status"), REASONS.get(status, status))
        state = SIM if good or rolled else SKIP if status == "NOT_RUN" else FAILED
        evidence = receipt_text(op)
        if state == FAILED:
            gap = cost(op)["shortfallWei"]
            if gap is not None and int(gap):
                info += f"，按本金与手续费预留计算，还差 {eth(int(gap))} ETH（{gap} wei）"
            risk(
                "NATIVE_FAILURE",
                label + "未通过",
                info + "。请核对分支起点的 ETH、本金与手续费预留，再重新预演。",
                FAILED,
            )
        if "after" in op:
            b, a = op["before"], op["after"]
            info += f"。余额 {eth(int(b['balance_wei']))} → {eth(int(a['balance_wei']))} ETH，nonce {b['nonce']} → {a['nonce']}"
            if key in ("migration", "rollback"):
                evidence += f" · 委托代码 {b['code']} → {a['code']}，非零存储槽 {len(b['storage'])} → {len(a['storage'])}"
            else:
                info += f"。收款方到账 {eth(int(op['receiver_delta_wei']))} ETH"
        add("迁移与 ETH", label, state, info + "。", evidence)
        if key == "migration" and "gas_budget_wei" not in op and not op.get("receipt"):
            fee(key, label, reference=estimates[key])
        else:
            fee(key, label, op)


def review(r):
    """Build the human and machine readable summaries from the same evidence."""
    archived = r.get("source") in ("PUBLIC_ARCHIVE", "PUBLIC_PROOFS")
    readonly = "migration" not in r
    m = r.get("migration", {})
    initial = r.get("initial", m.get("before", {}))
    balance = int(initial["balance_wei"])
    price = int(r["base_fee_wei"])
    groups = {}
    fees = {}
    risks = []

    def add(group, label, status, text, evidence=None):
        entry = {"label": label, "status": status, "text": text}
        if evidence:
            entry["evidence"] = evidence
        groups.setdefault(group, []).append(entry)

    def risk(code, label, text, status=UNKNOWN):
        risks.append({"code": code, "label": label, "status": status, "text": text})

    def fee(key, label, op=None, *, reference=None):
        f = reference or cost(op or {})
        fees[key] = dict(f, label=label)
        if f["status"] != "CALL_ONLY":
            add("费用与准备", label, *costs.fee_text(f))

    provider = r.get("provider", "PublicNode")
    add("快照与证明", "地址", VERIFIED, r["address"])
    add("快照与证明", "固定区块", VERIFIED, f"以太坊主网 #{r['block']} · {r['hash']}")
    add(
        "快照与证明",
        "主网状态根",
        VERIFIED,
        r["mainnetRoot"] + " · 用于验证账户与所选存储证明。",
    )
    if profile := r.get("readProfile"):
        labels = {
            "account": "账户读取与核验",
            "hydrate": "补齐合约和存储",
            "discover": "资产发现与依赖",
            "proofs": "核验账户和存储证明",
            "replay": "导入与只读重放",
        }
        for key, row in profile["stages"].items():
            note = "（账户核实后最久）" if key == profile["slowestStage"] else ""
            text = (
                f"{labels[key]}{note} · {row['elapsedMs']} 毫秒，"
                f"节点请求 {row['rpcCalls']} 次，失败 {row['rpcFailures']} 次，"
                f"重试 {row['rpcRetries']} 次，合约回退 {row['rpcReverts']} 次。"
            )
            if row.get("reusedCalls"):
                text += f"复用已核验的相同查询 {row['reusedCalls']} 次。"
            add("快照与证明", "只读耗时", "中断" if row["failed"] else "实测", text)
    if r.get("accountOnly"):
        kind = r["kind"]
        add("快照与证明", "账户存储根", VERIFIED, r["storageRoot"])
        add("快照与证明", "节点", UNKNOWN, f"{provider} · 未独立核验共识最终性。")
        add("账户与资产", "账户类型", VERIFIED, f"{kind} · 代码 {r['bytes']} 字节")
        add(
            "账户与资产", "ETH 余额", VERIFIED, f"{eth(balance)} ETH · nonce {initial['nonce']}"
        )
        if kind == "委托账户":
            add("账户与资产", "委托目标", VERIFIED, "0x" + r["code"][8:])
        risk(
            "UNSUPPORTED",
            "暂不支持迁移预演",
            r["accountOnly"] + "目前只支持无代码、无存储的普通账户进行条件迁移。",
            UNSUPPORTED,
        )
        risk(
            "ACCOUNT_ONLY",
            "资产与授权未核验",
            "只核实了账户信息。代币、NFT、授权和迁移费用均未知，未验证控制权，也未执行转账。",
        )
        for row in risks:
            add("风险与建议", row["label"], row["status"], row["text"])
        return {
            "version": 2,
            "title": f"{kind} · 仅核实账户信息",
            "overview": {
                "mode": "ACCOUNT_ONLY",
                "source": "联网主网账户",
                "balanceEth": eth(balance),
                "switch": UNSUPPORTED,
                "activeGrants": None,
                "failures": 0,
                "pending": 0,
            },
            "groups": groups,
            "fees": {},
            "positions": [],
            "risks": risks,
            "reference": None,
        }
    reference, estimates = costs.reference(price, balance)
    add(
        "快照与证明",
        "导入局部根",
        VERIFIED,
        r["localRoot"] + " · 仅重算导入的账户和存储槽，覆盖范围与主网根不同。",
    )
    scope = r["proofScope"]
    add(
        "快照与证明",
        "核验范围",
        VERIFIED,
        f"{len(scope)} 个账户，{sum(map(len, scope.values()))} 个存储槽。证据列出地址与槽键。",
    )
    stats = r.get("proofStats") or (r.get("sandbox") or {}).get("proofStats")
    if stats and not archived:
        add(
            "快照与证明",
            "证明请求",
            VERIFIED,
            f"同一区块请求 {stats['requests']} 次，复用 {stats['reused']} 次并重新核验，累计用时 {stats['elapsedMs']} 毫秒。",
        )
    source = "离线复核历史公开证明，原始来源为 " if archived else "本次读取自 "
    add(
        "快照与证明",
        "来源与时效",
        UNKNOWN,
        source + provider + "，未独立核验共识最终性，余额和授权可能已经变化。",
    )
    add(
        "账户与资产",
        "ETH 起点",
        VERIFIED,
        f"{eth(balance)} ETH · {balance} wei · nonce {initial['nonce']}",
    )
    checks = base_views(r, add)
    add(
        "前提与限制",
        "控制权",
        UNKNOWN,
        "真实控制权、持有人同意和旧密钥失效均未验证。空代码不能证明可以签名。",
    )
    if readonly:
        add("前提与限制", "执行环境", SKIP, "仅完成只读核对，未切换权限或发起转移。")
    else:
        add(
            "前提与限制",
            "执行环境",
            SIM,
            "旧密钥授权为假设。沙盒链 31337，临时测试密钥，未广播。",
        )
        add(
            "前提与限制",
            "沙盒接收方",
            SIM,
            RECEIVER
            + " · 在沙盒中设为无代码账户，代币余额核对相应合约存储。每次试转使用独立副本。",
        )
    if readonly and r.get("code") != "0x":
        risk("UNSUPPORTED", "仅可只读核验", "当前只支持空代码、空存储的账户切换。", UNSUPPORTED)
    if balance == 0:
        risk("NO_ETH", "快照余额", "0 ETH", "提示")
    elif balance < sum(int(item["estimatedWei"]) for item in estimates.values()):
        risk("LOW_ETH", "快照余额", "低于自付手续费参考值。", "提示")
    if r["address"] == "0x" + "0" * 36 + "dead":
        risk(
            "BURN_ADDRESS",
            "销毁地址样本",
            "不要向此地址转账。沙盒假设不代表任何人能够控制这个地址。",
        )
    scope_rows(r, add, risk)
    add(
        "费用与准备",
        "计价条件",
        "参考估算",
        f"固定块基础费 {price} wei/gas，优先费为零。参考值使用独立的 EELS Bogota 测试账户回执，依次自付部署、委托、切换及一笔 ETH 转账，仅估手续费。真实部署方式、代付、网络费用与总价未知。",
    )
    for key in ("deployment", "delegation"):
        fee(key, costs.STAGES[key], reference=estimates[key])
    add(
        "费用与准备",
        "部署与委托合计",
        "参考估算",
        f"参考合计 {eth(int(reference['setupWei']))} ETH，相对原余额的手续费缺口 {reference['setupShortfallWei']} wei。条件预演直接设置引导委托，未扣除这两项。",
    )
    if readonly:
        for key in ("migration", "followup"):
            fee(key, costs.STAGES[key], reference=estimates[key])
    else:
        funds = r.get("sandboxFunding")
        if funds and int(funds["added_wei"]):
            add("费用与准备", "沙盒注入", SIM, f"+{eth(int(funds['added_wei']))} ETH")
        add(
            "费用与准备",
            "结算边界",
            SIM,
            "切换和回滚从同一沙盒起点执行。试转和撤销各自从切换后开始，独立分支费用不能相加。",
        )
        native_rows(r, add, fee, risk, estimates)
    positions = render_assets(r, checks, add, fee, risk)
    if (
        not readonly
        and r.get("assets", {}).get("WETH", {}).get("status") == "UNKNOWN"
        and not archived
        and "WETH" not in checks
    ):
        risk("WETH_UNKNOWN", "WETH 操作未核对", "缺少 WETH 代码或存储证明，不能推断可用余额。")
    for row in risks:
        add("风险与建议", row["label"], row["status"], row["text"])
    failures = sum(
        row["code"] in ("NATIVE_FAILURE", "ASSET_INCOMPLETE") and row["status"] == FAILED
        for row in risks
    )
    pending = sum(
        row["code"] == "ASSET_INCOMPLETE" and row["status"] != FAILED for row in risks
    )
    if readonly:
        title = "只读核验范围"
    elif m.get("status") != "SUCCESS":
        title = "条件切换未通过"
    elif failures:
        title = "条件切换已模拟 · 含失败项"
    elif pending:
        title = "条件切换已模拟 · 部分操作待核对"
    else:
        title = "条件切换已模拟"
    overview = {
        "mode": "READ_ONLY" if readonly else "CONDITIONAL",
        "source": "离线公开样本" if archived else "联网主网快照",
        "balanceEth": eth(balance),
        "injectedEth": eth(int(r.get("sandboxFunding", {}).get("added_wei", 0))),
        "failures": failures,
        "pending": pending,
        "switch": SKIP if readonly else SIM if m.get("status") == "SUCCESS" else FAILED,
        "activeGrants": sum(p["activeGrant"] for p in positions),
    }
    return {
        "version": 2,
        "title": title,
        "overview": overview,
        "groups": groups,
        "fees": fees,
        "positions": positions,
        "risks": risks,
        "reference": reference,
    }
