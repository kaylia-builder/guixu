"""Isolated EOA rehearsal on an already verified in-memory prestate. No RPC."""

from . import assets, mainnet, portfolio, sandbox, snapshot, statement, token_ops
from . import rehearsal as engine
from .migration import require
from .protocol import qty, raw


def run(frozen, *, progress=None):
    result = _run(frozen, progress or (lambda _: None))
    result["review"] = statement.review(result)
    return result


def _run(frozen, progress):
    progress("正在重新核对本地快照和只读结果")
    addr, head, alloc = frozen["address"], frozen["header"], frozen["alloc"]
    mainnet.verify_header(head)
    initial = engine.account(alloc, addr)
    require(initial["code"] == "0x" and not initial["storage"], "plain EOA required")
    evm = sandbox.engine_path()
    output = sandbox.import_alloc(evm, head, alloc)
    require(
        not output["result"].get("blockException")
        and output["result"]["stateRoot"] == frozen["root"],
        "initial state mismatch",
    )
    snapshot.checked_alloc(alloc, output)

    def verify_views(state):
        require(frozen["queries"], "missing queries")
        results = portfolio.execute(
            {"header": head, "caller": addr, "queries": frozen["queries"], "alloc": state},
            evm.with_name("python"),
        )
        for ref, res in zip(frozen["values"], results, strict=True):
            require(
                not res["error"] and raw(res["value"], 32) == raw(ref, 32),
                "missing or changed dependency",
            )
        return len(results)

    verify_views(alloc)
    price = qty(head["baseFeePerGas"])
    provider = frozen.get("provider", "PublicNode")
    report = {
        "source": frozen.get("source", "MAINNET"),
        "sample": frozen.get("sample"),
        "sampleTitle": frozen.get("sampleTitle"),
        "inventory": frozen.get("inventory"),
        "assetResults": [],
        "address": addr,
        "block": qty(head["number"]),
        "hash": head["hash"],
        "mainnetRoot": head["stateRoot"],
        "localRoot": frozen["root"],
        "proofScope": statement.proof_scope(alloc),
        "sourceChain": 1,
        "proofRetries": frozen.get("proofRetries", []),
        "proofStats": frozen.get("proofStats"),
        "provider": provider,
        "scope": f"单一 {provider} 主网快照，未独立验证共识。仅限列明的查询和操作。各笔试转互相独立。",
        "base_fee_wei": price,
        "checks": [
            dict(q, value=v, label=label)
            for q, v, label in zip(
                frozen["queries"],
                frozen["values"],
                frozen.get("labels", ["只读查询"] * len(frozen["queries"])),
                strict=True,
            )
        ],
        "executionChain": 31337,
        "initial": initial,
        "assumption": "旧密钥授权仅为假设，未验证原签名。临时测试密钥，仅限本地。",
        "unknown": "未验证真实控制权、旧密钥失效、未列出的资产与授权及实际部署费用。",
        "assets": {
            "WETH": {"status": "NOT_RUN"},
            "unknown": "代入调用者仅限资产合约内部，不验证真实授权方的调用入口、Permit2 签名或市场订单。",
        },
        "views": None,
    }
    for name in ("migration", "rollback", "small_probe", "native_probe"):
        report[name] = {"status": "NOT_RUN"}
    records = (frozen.get("inventory") or {}).get("verified", [])
    for row in records:
        require(
            token_ops.read(head, alloc, addr, row["item"]) == row["before"],
            "initial state mismatch",
        )
    if initial["balance_wei"] == 0:
        report["migration"] = {"status": "INSUFFICIENT_GAS_FUNDS"}
        return report

    actions = {}
    duplicate = next(
        (
            i
            for i, v in enumerate(records)
            if v["item"]["contract"] == assets.WETH and v["item"]["operator"] == assets.PERMIT2
        ),
        None,
    )
    if duplicate is not None:
        report["assets"]["WETH"] = {"status": "IN_ASSET_RESULTS", "index": duplicate}
    elif report["source"] == "PUBLIC_ARCHIVE" and report["sample"] != "core":
        report["assets"]["WETH"] = {"status": "BASELINE_NOT_REQUESTED"}
    else:
        try:
            assets.read_state(alloc, assets.WETH, addr, assets.PERMIT2)
        except ValueError:
            report["assets"]["WETH"] = {
                "status": "UNKNOWN",
                "reason": "合约缺失、代码不支持或缺少余额或授权证明",
            }
        else:
            actions = assets.calls(assets.WETH, addr, assets.PERMIT2)
    native_weth = bool(actions)
    actions.update(token_ops.plan_calls(records, addr))
    progress("正在准备临时测试密钥并执行条件切换")
    plan = engine.prepare(addr, initial["nonce"], price, calls=actions)
    start = engine.authorized_copy(alloc, addr, plan)
    require(
        engine.account(start, addr) == dict(initial, code="0xef0100" + plan["bootstrap"][2:]),
        "unexpected setup",
    )
    migrated, step = engine.execute_step(head, start, plan, addr, "migration")
    report["migration"] = step
    if step["status"] != "SUCCESS":
        return report
    progress("正在验证末帧失败后的权限与存储回滚")
    _, failed = engine.execute_step(
        head, start, dict(plan, migration=plan["rollback"]), addr, "migration"
    )
    require(
        failed["status"] == "FRAME_GAS_LIMIT_REACHED"
        and failed["frames"] == ["0x1"] * 4 + ["0x0"]
        and failed["before"] == step["before"]
        and qty(failed["receipt"]["frameReceipts"][4]["gasUsed"]) == 1
        and failed["before"]["storage"] == failed["after"]["storage"]
        and failed["before"]["code"] == failed["after"]["code"],
        "rollback not confirmed",
    )
    report["rollback"] = failed
    # execute_step has proven all non-sender rows unchanged. Keep their proven zero slots.
    state = {**alloc, **{k: v for k, v in migrated.items() if k not in alloc or k == addr}}
    state[addr] = dict(
        migrated[addr],
        storage={
            mainnet.word(k): mainnet.word(v) for k, v in migrated[addr]["storage"].items()
        },
    )
    report["views"] = verify_views(state)
    if native_weth:
        progress("正在核对 WETH 余额、授权及回滚")
        try:
            report["assets"]["WETH"] = assets.exercise(
                head, state, plan, addr, assets.WETH, assets.PERMIT2
            )
        except ValueError as exc:
            available = step["after"]["balance_wei"]
            budget = plan["assets"][assets.WETH + "direct"]["gas_limit"] * price
            if str(exc) == "insufficient gas funds" and available < budget:
                report["assets"]["WETH"] = {
                    "status": "INSUFFICIENT_GAS_FUNDS",
                    "gas_budget_wei": budget,
                    "available_wei": available,
                }
            else:
                report["assets"]["WETH"] = {
                    "status": "UNKNOWN",
                    "reason": "回执、预算或资产状态未通过核对。",
                }
    for i, row in enumerate(records):
        progress(f"正在验证资产和权限 · {i + 1}/{len(records)} · {row['item']['symbol']}")
        report["assetResults"].append(token_ops.exercise(head, state, plan, addr, row, i))
    progress("正在分别验证两档 ETH 到账与费用")
    for name in ("small_probe", "native_probe"):
        _, report[name] = engine.execute_step(head, migrated, plan, addr, name)
    if (
        report["small_probe"]["funding"] != "SUFFICIENT"
        and step["after"]["balance_wei"] >= plan["minimum_probe"]["gas_limit"] * price + 1
    ):
        progress("余额有限，正在独立验证 1 wei 试转")
        _, report["minimum_probe"] = engine.execute_step(
            head, migrated, plan, addr, "minimum_probe"
        )
    return report
