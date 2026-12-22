"""Independent post-handover branches on pinned WETH9 and local test fixtures."""

import json
import subprocess
from pathlib import Path

from . import mainnet, sandbox, snapshot
from . import rehearsal as engine
from .fork_plan import PERMIT2 as PERMIT2
from .fork_plan import WETH as CONTRACTS
from .mainnet import word
from .migration import require
from .protocol import digest, qty, raw

WETH = CONTRACTS[1]
CODE_HASH = "d0a06b12ac47863b5c7be4185c2deaad1c61557033f56c7d4ea74429cbb25e23"
RECEIVER = "0x" + format(0xBEEFCAFE, "040x")
NFT = "0x" + format(0x72101, "040x")
SPENDERS = ["0x" + format(i, "040x") for i in (0x72102, 0x72103)]


def slot(a, n):
    return "0x" + digest(raw(word(a)) + raw(word(n))).hex()


def slots(token, a, spender):
    if token == WETH:
        return [slot(a, "3"), slot(RECEIVER, "3"), slot(spender, slot(a, "4"))]
    require(token == NFT and spender == SPENDERS[1], "unsupported token")
    return [word(str(i)) for i in (2, 3, 1, 0)]


def read_state(state, token, a, spender):
    require(token in state, "missing contract")
    row = state[token]
    if token == WETH:
        require(digest(raw(row["code"])).hex() == CODE_HASH, "unsupported WETH code")
    keys = slots(token, a, spender)
    require(all(k in row["storage"] for k in keys), "missing proof slots")
    values = [int(row["storage"][k], 16) for k in keys]
    result = {"sender": str(values[0]), "receiver": str(values[1]), "approval": str(values[2])}
    if token == NFT:
        result["owner"] = "0x" + format(values[3], "040x")
    return result


def calls(token, a, spender, lab=False):
    def data(selector, *args):
        return "0x" + selector + "".join(word(x)[2:] for x in args)

    direct = (
        data("a9059cbb", RECEIVER, "1") if token == WETH else data("23b872dd", a, RECEIVER, "1")
    )
    revoke = data("095ea7b3", spender, "0") if token == WETH else data("095ea7b3", "0", "1")
    actions = {"direct": direct, "rollback": direct, "revoke": revoke}
    if lab:
        actions["use"] = actions["denied"] = data("23b872dd", a, RECEIVER, "1")
        if token == WETH:
            actions["excess"] = data("a9059cbb", RECEIVER, "11")
    return {
        token + name: {
            "data": value,
            "target": spender if name in ("use", "denied") else token,
            "offset": 2 if name == "denied" else 1,
            "rollback": name == "rollback",
        }
        for name, value in actions.items()
    }


def branch(head, state, plan, a, token, spender, name, expected):
    before = engine.account(state, a)
    tx = plan["assets"][token + name]
    wire = tx["wire"]
    frame = wire["frames"][2]
    operation = "revoke" if name == "revokeRollback" else name
    request = calls(token, a, spender, spender in SPENDERS)[token + operation]
    price = qty(head["baseFeePerGas"])
    require(
        wire["sender"] == a
        and qty(wire["nonce"]) == before["nonce"]
        and frame["target"] == request["target"]
        and frame["data"] == request["data"]
        and all(qty(f["value"]) == 0 for f in wire["frames"]),
        "unexpected asset call",
    )
    require(before["balance_wei"] >= tx["gas_limit"] * price, "insufficient gas funds")
    output, result = engine.transition(head, state, wire)
    require(not result["rejected"] and len(result["receipts"]) == 1, "missing asset receipt")
    receipt = result["receipts"][0]
    raw(receipt["transactionHash"], 32)
    frames = receipt["frameReceipts"]
    statuses = [f["status"] for f in frames]
    pattern = {"SETTLED": [1, 1, 1], "REVERTED": [1, 1, 0], "ROLLED_BACK": [1, 1, 1, 0]}[
        expected
    ]
    require(
        receipt["payer"] == a and statuses == list(map(hex, pattern)), "asset receipt mismatch"
    )
    logs = []
    if expected == "SETTLED" and token == WETH:
        revoke = name == "revoke"
        event = (
            b"Approval(address,address,uint256)"
            if revoke
            else b"Transfer(address,address,uint256)"
        )
        logs = [
            {
                "address": token,
                "topics": [
                    "0x" + digest(event).hex(),
                    word(a),
                    word(spender if revoke else RECEIVER),
                ],
                "data": word("0" if revoke else "1"),
            }
        ]
    require([log for f in frames for log in f["logs"]] == logs, "event mismatch")
    if expected == "REVERTED":
        require(qty(frames[2]["gasUsed"]) < qty(frame["gasLimit"]), "asset gas exhausted")
    if expected == "ROLLED_BACK":
        require(qty(frames[3]["gasUsed"]) == 1, "wrong failure frame")
    fee = price * qty(receipt["cumulativeGasUsed"])
    require(
        0 < fee <= tx["gas_limit"] * price
        and engine.account(output, a)
        == dict(before, nonce=before["nonce"] + 1, balance_wei=before["balance_wei"] - fee),
        "asset payer mismatch",
    )
    require(
        output.keys() == state.keys()
        and all(
            engine.account(output, k) == engine.account(state, k)
            for k in state
            if k not in (token, a)
        ),
        "unrelated mutation",
    )
    old = read_state(state, token, a, spender)
    changes = {}
    keys = slots(token, a, spender)
    if expected == "SETTLED":
        if name == "revoke":
            changes[keys[2]] = 0
        else:
            changes = {keys[0]: int(old["sender"]) - 1, keys[1]: int(old["receiver"]) + 1}
            if token == NFT:
                changes.update({keys[2]: 0, keys[3]: int(RECEIVER, 16)})
            elif name == "use":
                changes[keys[2]] = int(old["approval"]) - 1
    row = dict(
        state[token],
        storage={**state[token]["storage"], **{k: word(str(v)) for k, v in changes.items()}},
    )
    require(
        engine.account(output, token) == engine.account({token: row}, token),
        "asset state mismatch",
    )
    # Restore explicit zero slots only from the checked prestate and expected writes.
    output[token] = row
    return output, {
        "status": expected,
        "before": old,
        "after": read_state(output, token, a, spender),
        "receipt": receipt,
        "fee_wei": fee,
        "nonce": before["nonce"],
        "post_nonce": str(before["nonce"] + 1),
        "postLocalRoot": result["stateRoot"],
        "gas_budget_wei": tx["gas_limit"] * price,
        "available_wei": before["balance_wei"],
    }


def exercise(head, state, plan, a, token, spender, lab=False):
    initial = read_state(state, token, a, spender)
    results = {}

    def run(name, expected="SETTLED", source=state):
        out, results[name] = branch(head, source, plan, a, token, spender, name, expected)
        return out

    if int(initial["sender"]):
        run("direct")
        run("rollback", "ROLLED_BACK")
    else:
        run("direct", "REVERTED")
    if int(initial["approval"]):
        revoked = run("revoke")
        if lab:
            run("use")
            run("denied", "REVERTED", revoked)
    if lab and token == WETH:
        run("excess", "REVERTED")
    return results


def lab():
    folder = Path("fixtures/mainnet/26667143")
    wallet, contract = [
        json.loads((folder / f"{name}.json").read_text()) for name in ("wallet", "contract")
    ]
    a = wallet["address"]
    head = wallet["header"]
    state = mainnet.verified_alloc(wallet) | mainnet.verified_alloc(contract, head["hash"])
    codes = json.loads(
        subprocess.check_output(
            [
                engine.EELS / ".venv/bin/python",
                "-I",
                Path(__file__).with_name("_asset_fixture.py"),
            ],
            text=True,
        )
    )
    for target, code in zip([NFT, *SPENDERS], codes, strict=True):
        require(target not in state, "collision")
        state[target] = {"code": code, "storage": {}, "balance": "0x0", "nonce": "0x1"}
    actions = {}
    for token, spender, values in [
        (WETH, SPENDERS[0], [10, 0, 3]),
        (NFT, SPENDERS[1], [1, 0, int(SPENDERS[1], 16), int(a, 16)]),
    ]:
        state[token]["storage"].update(
            dict(zip(slots(token, a, spender), [word(str(v)) for v in values], strict=True))
        )
        actions.update(calls(token, a, spender, True))
    imported = sandbox.import_alloc(sandbox.engine_path(), head, state)
    snapshot.checked_alloc(state, imported)
    plan = engine.prepare(a, qty(state[a]["nonce"]), qty(head["baseFeePerGas"]), calls=actions)
    migrated, step = engine.execute_step(
        head, engine.authorized_copy(state, a, plan), plan, a, "migration"
    )
    require(step["status"] == "SUCCESS", "migration failed")
    for token in (WETH, NFT):
        migrated[token] = state[token]
    return {
        "scope": "SYNTHETIC_ASSETS",
        "address": a,
        "hash": head["hash"],
        "localRoot": imported["result"]["stateRoot"],
        "migration": step,
        "WETH": exercise(head, migrated, plan, a, WETH, SPENDERS[0], True),
        "NFT": exercise(head, migrated, plan, a, NFT, SPENDERS[1], True),
    }
