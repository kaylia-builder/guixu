"""Conditional, offline migration of the accepted block 26667367 snapshot."""

import json
import subprocess
from pathlib import Path

from trie.constants import BLANK_NODE_HASH

from .mainnet import word
from .migration import AMOUNT, REVISION, require
from .portfolio import execute, read
from .protocol import digest, qty, raw
from .reports import snapshot_passed, write_snapshot
from .snapshot import checked_alloc, compare_queries, load_snapshot

SMALL_AMOUNT = 10**13  # 0.00001 ETH, fixed before execution
BLOCK = 26667367
BLOCK_HASH = "0x49167c71ce7b7d41a0af857e55674f0ad58c4161c9d8043d64a9fcf3361dabc8"
# Pin this specific Step 1 account set without publishing its addresses or proofs.
LOCAL_ROOT = "0xe1cc511c833f307ff15b42b59ba9409830134c2c4a95d165a20b699b759171b2"
EELS = Path(".guixu/eels")


def load_checked(bundle, step1):
    report = read(step1 / "report.json")
    require(
        report["block"] == BLOCK
        and report["blockHash"] == BLOCK_HASH
        and report["local_state_root"] == LOCAL_ROOT
        and report["environment"] == "REAL_ACCOUNT_SIMULATION"
        and report["verification"]["initial_state"] == "VERIFIED"
        and not report["mismatched"],
        "unexpected Step 1 evidence",
    )
    address = report["address"]
    payload, views = load_snapshot(bundle, address, BLOCK, BLOCK_HASH)
    require(payload == read(step1 / "input.json"), "Step 1 input differs from bundle")
    sandbox = read(step1 / "sandbox.json")
    alloc = checked_alloc(payload["alloc"], sandbox)
    require(sandbox["result"]["stateRoot"] == LOCAL_ROOT, "different Step 1 state")
    sender = alloc[address]
    balance = str(qty(sender["balance"]))
    require(
        report["initial_balance_wei"] == {"snapshot": balance, "eels": balance}
        and report["nonce"] == qty(sender["nonce"]),
        "Step 1 account differs from proof",
    )
    # Only this proven empty EOA storage permits treating absent wallet slots as zero.
    wallet = read(bundle / "wallet.json")
    require(
        sender["code"] == "0x"
        and not sender["storage"]
        and raw(wallet["proof"]["storageHash"], 32) == BLANK_NODE_HASH,
        "expected plain EOA with empty storage",
    )
    # Bind Step 1 results to the actual views, including their labels and return values.
    results = execute(payload, EELS / ".venv/bin/python")
    checks, gaps = compare_queries(address, views, results, alloc)
    require(
        checks == report["checks"]
        and gaps == report["uncovered_items"]
        and not any(c["status"] == "MISMATCH" for c in checks),
        "Step 1 queries differ from proof-backed replay",
    )
    return report, payload["header"], alloc


def replay_after(evidence, header, original, migrated):
    # t8n omits zero slots and shortens keys. Restore only proven zeros on
    # unchanged contracts, never infer values for missing dependencies.
    alloc = {}
    for address, row in migrated.items():
        slots = {word(k): word(v) for k, v in row["storage"].items()}
        for key in original.get(address, {}).get("storage", {}):
            slots.setdefault(key, word("0"))
        alloc[address] = dict(row, storage=slots)

    views = [
        {
            "to": c["to"],
            "data": c["data"],
            "label": c["label"],
            "value": c["mainnet"]["value"],
            "expected_revert": c["mainnet"]["reverted"],
        }
        for c in evidence["checks"]
    ]
    payload = {
        "alloc": alloc,
        "header": header,
        "caller": evidence["address"],
        "queries": [{"to": v["to"], "data": v["data"]} for v in views],
    }
    results = execute(payload, EELS / ".venv/bin/python")
    checks, _ = compare_queries(evidence["address"], views, results, alloc)
    for before, after in zip(evidence["checks"], checks, strict=True):
        after["before_status"] = before["status"]
        if before["status"] != "MATCH" and after["status"] == "MATCH":
            after["status"] = "UNVERIFIED_BEFORE"
    matched = sum(c["status"] == "MATCH" for c in checks)
    mismatched = sum(c["status"] == "MISMATCH" for c in checks)
    return {
        "matched": matched,
        "mismatched": mismatched,
        "unverified": len(checks) - matched - mismatched,
        "checks": checks,
    }


def funding(balance, budget, amount):
    if balance < budget:
        return "INSUFFICIENT_GAS_FUNDS"
    if balance < amount:
        return "INSUFFICIENT_TRANSFER_BALANCE"
    if balance - budget < amount:
        return "INSUFFICIENT_AFTER_GAS_RESERVATION"
    return "SUFFICIENT"


def prepare(
    address, nonce, base_fee, *, migration_gas_limit=200_000, self_check_gas=200_000, calls=None
):
    revision = subprocess.check_output(
        ["git", "-C", EELS, "rev-parse", "HEAD"], text=True
    ).strip()
    require(revision == REVISION, "unexpected EELS revision")
    subprocess.run(["git", "-C", EELS, "diff", "--quiet", "HEAD", "--"], check=True)
    params = {
        "address": address,
        "nonce": nonce,
        "base_fee": base_fee,
        "amount": AMOUNT,
        "small_amount": SMALL_AMOUNT,
        "migration_gas_limit": migration_gas_limit,
        "self_check_gas": self_check_gas,
        "calls": calls,
    }
    worker = Path(__file__).with_name("_bogota_rehearsal.py")
    result = subprocess.run(
        [EELS / ".venv/bin/python", "-I", worker],
        input=json.dumps(params),
        capture_output=True,
        text=True,
        timeout=120,
    )
    require(not result.returncode, "EELS frame preparation failed")
    return json.loads(result.stdout)


def transition(header, alloc, wire):
    require(qty(wire["chainId"]) == 31337, "local test chain required")
    # Same state-test environment as the verified import. No mining or RPC.
    env = {
        "currentCoinbase": header["miner"],
        "currentGasLimit": header["gasLimit"],
        "currentNumber": header["number"],
        "currentTimestamp": header["timestamp"],
        "currentRandom": header["mixHash"],
        "currentBaseFee": header["baseFeePerGas"],
        "currentExcessBlobGas": header["excessBlobGas"],
        "blockHashes": {},
        "withdrawals": [],
        "slotNumber": "0x0",
    }
    proc = subprocess.run(
        [
            EELS / ".venv/bin/ethereum-spec-evm",
            "t8n",
            "--state.fork",
            "Bogota",
            "--state.chainid",
            "31337",
            "--state-test",
            "--input.alloc",
            "stdin",
            "--input.env",
            "stdin",
            "--input.txs",
            "stdin",
            "--output.alloc",
            "stdout",
            "--output.result",
            "stdout",
        ],
        input=json.dumps({"env": env, "alloc": alloc, "txs": [wire]}),
        text=True,
        capture_output=True,
        timeout=90,
    )
    require(not proc.returncode, "EELS transaction failed: " + proc.stderr[-300:])
    data = json.loads(proc.stdout)
    require(not data["result"].get("blockException"), "unexpected EELS block exception")
    return data["alloc"], data["result"]


def account(alloc, address):
    row = alloc[address]
    return {
        "balance_wei": int(row["balance"], 16),
        "nonce": int(row["nonce"], 16),
        "code": row["code"],
        "storage": {
            str(int(k, 16)): hex(int(v, 16)) for k, v in row["storage"].items() if int(v, 16)
        },
    }


def authorized_copy(alloc, address, plan):
    bootstrap, wallet = plan["bootstrap"], plan["wallet"]
    require(
        set(plan["contracts"]) == {bootstrap, wallet} and bootstrap != wallet,
        "invalid local wallets",
    )
    require(
        not ({bootstrap, wallet, plan["recipient"]} & alloc.keys()), "local address collision"
    )
    state = alloc.copy()
    for target, code in plan["contracts"].items():
        require(raw(target, 20) == digest(raw(code))[-20:], "unexpected local code")
        state[target] = {"nonce": "0x1", "balance": "0x0", "code": code, "storage": {}}
    state[address] = dict(alloc[address], code="0xef0100" + bootstrap[2:])
    return state


def execute_step(header, state, plan, address, name):
    migrating = name == "migration"
    amount = {
        "migration": 0,
        "native_probe": AMOUNT,
        "small_probe": SMALL_AMOUNT,
        "minimum_probe": 1,
    }[name]
    recipient = plan["recipient"]
    require(recipient not in state, "expected untouched local recipient")
    before = account(state, address)
    tx = plan[name]
    wire = tx["wire"]
    price = qty(header["baseFeePerGas"])
    budget = tx["gas_limit"] * price
    require(
        wire["sender"] == address
        and qty(wire["nonce"]) == before["nonce"]
        and qty(wire["chainId"]) == 31337
        and qty(wire["maxPriorityFeePerGas"]) == 0
        and sum(qty(f["value"]) for f in wire["frames"]) == amount
        and (
            migrating
            or (
                wire["frames"][-1]["target"] == recipient
                and qty(wire["frames"][-1]["value"]) == amount
            )
        ),
        "unexpected transaction input",
    )
    funds = funding(before["balance_wei"], budget, amount)
    output, result = transition(header, state, wire)
    after = account(output, address)
    # The sole allowed extra account is an initially absent local receiver.
    credit = 0
    if recipient in output:
        receiver = account(output, recipient)
        credit = receiver["balance_wei"]
        require(
            not migrating
            and credit == amount
            and receiver == {"balance_wei": amount, "nonce": 0, "code": "0x", "storage": {}},
            "incorrect local recipient",
        )
    require(
        output.keys() - {recipient} == state.keys()
        and all(account(output, k) == account(state, k) for k in state if k != address),
        "unexpected change outside sender and recipient",
    )
    receipt = result["receipts"][0] if result["receipts"] else None
    raw(result["stateRoot"], 32)
    step = {
        "initial_address": address,
        "final_address": address,
        "before": before,
        "after": after,
        "amount_wei": amount,
        "funding": funds,
        "gas_budget_wei": budget,
        "max_fee_wei": qty(wire["maxFee"]),
        "receipt": receipt,
        "rejected": result["rejected"],
        "state_root": result["stateRoot"],
        "gas_used": 0,
        "fee_wei": 0,
        "frames": [],
    }
    if not migrating:
        step["receiver_delta_wei"] = credit
    if result["rejected"]:
        require(
            before == after
            and not credit
            and not result["receipts"]
            and qty(result["gasUsed"]) == 0
            and len(result["rejected"]) == 1,
            "rejection changed state",
        )
        gas_status = "NOT_CHARGED"
        if "InsufficientMaxFeeError" in result["rejected"][0]["error"]:
            gas_status = "GAS_FEE_CAP_TOO_LOW"
        elif funds == "INSUFFICIENT_GAS_FUNDS":
            gas_status = funds
        step.update(status="REJECTED", gas_status=gas_status)
        return output, step

    require(
        len(result["receipts"]) == 1 and receipt["payer"] == address,
        "unexpected payer or receipt count",
    )
    # The block execution meter differs from the payer's settled receipt gas.
    raw(receipt["transactionHash"], 32)
    gas = qty(receipt["cumulativeGasUsed"])
    fee = gas * price
    frames = [frame["status"] for frame in receipt["frameReceipts"]]
    require(
        0 < fee <= budget <= before["balance_wei"]
        and before["balance_wei"] - after["balance_wei"] == fee + credit
        and after["nonce"] == before["nonce"] + 1,
        "balance, gas or nonce mismatch",
    )
    step.update(gas_status="PAID", gas_used=gas, fee_wei=fee, frames=frames)
    # A failed frame that used its entire execution grant is observable.
    # A receipt alone cannot identify the specific exceptional halt.
    limit_reached = any(
        f["status"] == "0x0" and qty(f["gasUsed"]) == qty(request["gasLimit"])
        for f, request in zip(receipt["frameReceipts"], wire["frames"], strict=True)
    )
    if migrating:
        if frames == ["0x1"] * 5:
            require(
                after["code"] == "0xef0101" + plan["wallet"][2:]
                and after["storage"] == {"1": plan["pq_key_id"], "2": "0x1"}
                and int(plan["pq_key_id"], 16) != 0,
                "PQ handover or self-check failed",
            )
            step["status"] = "SUCCESS"
        else:
            require(
                after["code"] == before["code"] and after["storage"] == before["storage"],
                "failed migration did not roll back",
            )
            step["status"] = "FRAME_GAS_LIMIT_REACHED" if limit_reached else "FRAME_FAILED"
    else:
        require(
            frames[:2] == ["0x1", "0x1"]
            and after["code"] == before["code"]
            and after["storage"] == before["storage"],
            "unexpected native probe result",
        )
        if frames == ["0x1"] * 3:
            require(credit == amount and funds == "SUFFICIENT", "transfer did not settle")
            step["status"] = "SUCCESS"
        else:
            require(frames == ["0x1", "0x1", "0x0"] and not credit, "invalid failed transfer")
            step["status"] = funds if funds != "SUFFICIENT" else "FRAME_FAILED"
            if limit_reached:
                step["status"] = "FRAME_GAS_LIMIT_REACHED"
    return output, step


def rollback_control(header, start, plan, address, migration):
    """Force the last frame to fail and compare the original code and storage."""
    _, failed = execute_step(
        header, start, dict(plan, migration=plan["rollback"]), address, "migration"
    )
    require(
        failed["status"] == "FRAME_GAS_LIMIT_REACHED"
        and failed["frames"] == ["0x1"] * 4 + ["0x0"]
        and failed["before"] == migration["before"]
        and qty(failed["receipt"]["frameReceipts"][4]["gasUsed"]) == 1
        and failed["before"]["storage"] == failed["after"]["storage"]
        and failed["before"]["code"] == failed["after"]["code"],
        "rollback not confirmed",
    )
    return failed


def rehearse(bundle, step1, out, *, assume_old_key_authorized):
    require(assume_old_key_authorized is True, "explicit authorization assumption required")
    require(not out.exists(), "choose a new output directory")
    evidence, header, alloc = load_checked(bundle, step1)
    address = evidence["address"]
    initial = account(alloc, address)
    price = qty(header["baseFeePerGas"])
    plan = prepare(address, initial["nonce"], price)
    state = authorized_copy(alloc, address, plan)
    require(
        account(state, address) == dict(initial, code="0xef0100" + plan["bootstrap"][2:]),
        "authorization assumption modified snapshot funds, nonce or storage",
    )
    migrated, migration = execute_step(header, state, plan, address, "migration")
    success = migration["status"] == "SUCCESS"
    probe = {"status": "NOT_RUN"}
    small = {"status": "NOT_RUN"}
    views = None
    if success:
        views = replay_after(evidence, header, alloc, migrated)
        # Independent probes use the same post-migration nonce and balance.
        _, small = execute_step(header, migrated, plan, address, "small_probe")
        _, probe = execute_step(header, migrated, plan, address, "native_probe")
    report = {
        "environment": "REAL_ACCOUNT_SIMULATION",
        "status": "CONDITIONAL_MIGRATION_SUCCEEDED"
        if success
        else "CONDITIONAL_MIGRATION_FAILED",
        "old_key_authorization": "ASSUMED",
        "old_signature": "UNVERIFIED",
        "assumption": "Local delegation to a bootstrap accepting this temporary PQ key. No old-key signature.",
        "setup_gas": "NOT_SIMULATED",
        "excluded": ["wallet deployment", "initial delegation", "old-key authorization"],
        "engine": "EELS Bogota",
        "revision": REVISION,
        "chainId": 1,
        "execution_chain_id": 31337,
        "block": BLOCK,
        "blockHash": BLOCK_HASH,
        "snapshot_root": LOCAL_ROOT,
        "address": address,
        "initial": initial,
        "base_fee_per_gas_wei": price,
        "priority_fee_per_gas_wei": 0,
        "bootstrap": plan["bootstrap"],
        "wallet": plan["wallet"],
        "pq_key_id": plan["pq_key_id"],
        "local_recipient": plan["recipient"],
        "migration": migration,
        "native_probe": probe,
        "small_probe": small,
        "post_migration_views": views,
        "uncovered_items": evidence["uncovered_items"],
    }
    report["rehearsal_passed"] = snapshot_passed(report)
    out.mkdir(mode=0o700, parents=True)
    if success:
        (out / "post-migration.json").write_text(json.dumps(migrated, indent=2) + "\n")
    (out / "migration.json").write_text(json.dumps(report, indent=2) + "\n")
    write_snapshot(out, report)
    return report
