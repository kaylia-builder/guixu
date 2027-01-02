"""A single proof-backed account, an unmodified first run, and an optional ETH control."""

import json
import subprocess
from datetime import UTC, datetime

from trie.constants import BLANK_NODE_HASH

from . import (
    funding,
    initial,
    mainnet,
    migration_report,
    rehearsal,
    samples,
    sandbox,
    statement,
)
from .migration import require
from .protocol import qty, raw

EXAMPLE = "usdc"
EXAMPLE_ADDRESS = samples.SUBJECTS[EXAMPLE][0]
PROOF_KEYS = (
    "address",
    "accountProof",
    "balance",
    "nonce",
    "codeHash",
    "storageHash",
    "storageProof",
)
STEPS = ("migration", "rollback", "small_probe", "native_probe")
ERRORS = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    OverflowError,
    OSError,
    subprocess.SubprocessError,
)


def example():
    height, name, _ = samples.SAMPLES[EXAMPLE]
    # Deliberately ignore the token, grants, views and contract proofs in the archive.
    data = json.loads((samples.ROOT / str(height) / (name + ".json")).read_text())
    row = data["snapshots"][0]
    require(qty(row["header"]["number"]) == height, "wrong example height")
    return row, samples.BLOCKS[height]


def kind_of(code, storage_hash):
    if code == "0x":
        if raw(storage_hash, 32) == BLANK_NODE_HASH:
            return "普通账户（EOA 候选）"
        return "含存储的无代码账户"
    if mainnet.is_delegation(code):
        return "委托账户"
    return "合约账户"


def keep(steps, name, step):
    # Do not retain a partial receipt or let it invalidate earlier, checked steps.
    if step["receipt"]:
        frames = step["receipt"]["frameReceipts"]
        require([f["status"] for f in frames] == step["frames"], "frame mismatch")
        for frame in frames:
            # A failed atomic batch can skip the following frame (Bogota SKIPPED).
            require(frame["status"] in ("0x0", "0x1", "0x2"), "invalid frame status")
            qty(frame["gasUsed"])
            qty(frame["stateGasUsed"])
    else:
        require(step["status"] == "REJECTED" and step["rejected"], "missing receipt")
    steps[name] = step


def branch(head, alloc, address, plan, progress, steps):
    before = rehearsal.account(alloc, address)
    start = rehearsal.authorized_copy(alloc, address, plan)
    require(
        rehearsal.account(start, address)
        == dict(before, code="0xef0100" + plan["bootstrap"][2:]),
        "authorization changed initial state",
    )
    migrated, step = rehearsal.execute_step(head, start, plan, address, "migration")
    keep(steps, "migration", step)
    if step["status"] != "SUCCESS":
        return
    progress("正在验证迁移中断后的权限与存储回滚")
    rollback = rehearsal.rollback_control(head, start, plan, address, step)
    keep(steps, "rollback", rollback)
    progress("正在用新密钥分别试转 0.00001 ETH 和 0.01 ETH")
    for name in ("small_probe", "native_probe"):
        _, probe = rehearsal.execute_step(head, migrated, plan, address, name)
        keep(steps, name, probe)


def needs_funds(steps):
    return any(
        step["status"]
        in ("INSUFFICIENT_TRANSFER_BALANCE", "INSUFFICIENT_AFTER_GAS_RESERVATION")
        or step.get("gas_status") == "INSUFFICIENT_GAS_FUNDS"
        for step in steps.values()
    )


def details(address, provider, offline):
    return {
        "source": "PUBLIC_ARCHIVE" if offline else "MAINNET",
        "sourceChain": 1,
        "provider": provider,
        "address": address[:6] + "…" + address[-4:],
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "block": None,
        "hash": None,
        "proof": None,
        "kind": "尚未核实",
        "eligible": None,
        "base_fee_wei": None,
        "executionChain": 31337,
    }


def interrupted(address, provider, url, code):
    """A worker without a final result cannot attest to any step, even if progress arrived."""
    address = address.lower()
    info = details(address, provider, url is None)
    info["incomplete"] = "worker"
    problem = {
        504: "预演超时，未取得完整执行记录，无法确认迁移结果。请稍后重试。",
        503: "预演服务暂不可用或本次任务超出限制，无法确认结果。请稍后重试。",
    }.get(code, "未取得完整的预演记录，无法确认迁移结果。请重新预演。")
    return {"address": address, "report": migration_report.build(info, {}, {}, problem)}


def run(address, provider, url, progress, *, ready):
    """No provider fallback. A null URL is exclusively the pinned public example."""
    offline = url is None
    address = address.lower()
    info = details(address, provider, offline)

    def finish(original=None, funded=None, *, problem=None, evidence=None):
        report = migration_report.build(info, original or {}, funded or {}, problem)
        result = {"address": address, "report": statement.exact(report)}
        if evidence:
            result["raw"] = statement.exact(evidence)
        return result

    if not ready:
        return finish(problem="执行器暂不可用，未读取账户。请在执行器就绪后重试。")
    try:
        if offline:
            progress("正在核验公开样本的历史区块和账户证明")
            wallet, expected_hash = example()
            require(address == EXAMPLE_ADDRESS, "wrong sample address")
        else:
            progress("正在固定以太坊主网区块，读取账户证明")
            proofs = initial.ProofReader(progress)
            wallet = mainnet.capture(
                url, address, "finalized", [], None, lambda *args: proofs(mainnet.rpc, *args)
            )
            expected_hash = None
        require(
            wallet["address"].lower() == address and not wallet["storage"], "wrong proof scope"
        )
        alloc = mainnet.verified_alloc(wallet, expected_hash)
        wallet = dict(wallet, proof={key: wallet["proof"][key] for key in PROOF_KEYS})
        head = wallet["header"]
        price = qty(head["baseFeePerGas"])
        code = alloc[address]["code"]
        storage_hash = wallet["proof"]["storageHash"]
        kind = kind_of(code, storage_hash)
        info.update(
            block=qty(head["number"]),
            hash=head["hash"],
            base_fee_wei=price,
            kind=kind,
            eligible=code == "0x" and raw(storage_hash, 32) == BLANK_NODE_HASH,
            proof={
                "accounts": 1,
                "slots": 0,
                "mainnetRoot": head["stateRoot"],
                "storageRoot": storage_hash,
                "localRoot": None,
            },
        )
    except mainnet.RPCFailure:
        return finish(problem=f"{provider} 未能返回完整的主网数据。请稍后重试或手动更换节点。")
    except ERRORS as exc:
        if str(exc).startswith("account absent"):
            return finish(problem="该快照区块未找到此账户，无法预演。请核对以太坊主网地址。")
        return finish(problem="区块或账户证明未通过核验，未执行迁移。请重新获取快照。")

    if not info["eligible"]:
        return finish(
            problem=f"{kind}暂不支持迁移预演。当前仅支持无代码且自身存储为空的普通账户。"
        )
    progress(f"已核实普通账户候选 · #{info['block']}，正在导入账户副本")
    try:
        output = sandbox.import_alloc(sandbox.engine_path(), head, alloc)
        require(not output["result"].get("blockException"), "import error")
        checked = sandbox.compare_import(wallet, alloc, output)
        require(checked["status"] == "MATCH", "incomplete import")
        info["proof"]["localRoot"] = checked["local_state_root"]
    except ERRORS:
        return finish(problem="账户副本与已核验快照未能匹配，未执行迁移。请重新预演。")
    original, funded = {}, {}
    evidence = {"snapshot": wallet, "original": original, "funded": funded, "added_wei": 0}
    try:
        progress("正在按原余额模拟授权和抗量子密钥切换")
        plan = rehearsal.prepare(address, checked["nonce"], price)
        branch(head, alloc, address, plan, progress, original)
    except ERRORS:
        info["incomplete"] = next(name for name in STEPS if name not in original)
        return finish(
            original,
            problem="预演中断，未取得完整回执。下方仅列出已核实的步骤，请重新预演。",
            evidence=evidence if original else None,
        )
    if needs_funds(original):
        progress("原余额不足，正在独立副本中补充测试 ETH 进行对照")
        try:
            amount = funding.native_budget(plan, price)
            added = amount - int(checked["balance_wei"])
            if added > 0:
                trial = {address: dict(alloc[address], balance=hex(amount))}
                evidence["added_wei"] = added
                branch(head, trial, address, plan, progress, funded)
        except ERRORS:
            # Keep the verified original. Never promote it using a partial control.
            info["incomplete"] = "funded"
    progress("正在整理迁移结果、费用和验证依据")
    return finish(original, funded, evidence=evidence)
