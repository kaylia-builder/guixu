"""Offline WETH9 public allowance. Only emulate the spender at the token boundary."""

import json
from pathlib import Path

from . import assets, mainnet, portfolio, sandbox, snapshot, statement
from . import rehearsal as engine
from .assets import RECEIVER, WETH
from .mainnet import word
from .migration import require
from .protocol import digest, qty, raw

OWNER = "0xc0ffee900e5bb96783e4e71bb5b9dea46b9e11ee"
SPENDER = "0x0000000000000068f116a894984e2db1123eb395"
BLOCK_HASH = "0xd1affe04044a2898a46760b72f3eaba35734467131aec4cba1a7f0836518d74d"
FILE = Path("fixtures/mainnet/26678937/allowance.json")


def read(state):
    return assets.read_state(state, WETH, OWNER, SPENDER)


def use(h, state, denied=False):
    before = read(state)
    amount = int(before["approval"])
    require((amount == 0) == denied and int(before["sender"]) > 0, "invalid allowance control")
    data = "0x23b872dd" + word(OWNER)[2:] + word(RECEIVER)[2:] + word("1")[2:]
    # WETH9 runtime is pinned. This local message never executes spender code.
    payload = {
        "header": h,
        "caller": SPENDER,
        "alloc": {WETH: state[WETH]},
        "queries": [{"to": WETH, "data": data}],
    }
    (result,) = portfolio.execute(
        payload, sandbox.engine_path().with_name("python"), probe=True
    )
    require("missing" not in result, "unproven WETH dependency")
    if denied:
        require(
            # Pinned WETH9 runtime. 0x6db is the balance guard, 0x843 the
            # allowance guard. Both revert with empty data.
            result["error"] == "Revert"
            and result.get("revertPc") == 0x843
            and result["value"] == "0x"
            and not result["writes"]
            and not result["logs"],
            "unexpected denial",
        )
        after = before
    else:
        sender, receiver, approval = assets.slots(WETH, OWNER, SPENDER)
        writes = {
            sender: hex(int(before["sender"]) - 1),
            receiver: hex(int(before["receiver"]) + 1),
        }
        if amount != 2**256 - 1:
            writes[approval] = hex(amount - 1)
        event = {
            "address": WETH,
            "topics": [
                "0x" + digest(b"Transfer(address,address,uint256)").hex(),
                word(OWNER),
                word(RECEIVER),
            ],
            "data": word("1"),
        }
        require(
            result["error"] is None
            and result["value"] == word("1")
            and result["logs"] == [event]
            and result["writes"] == {WETH: writes},
            "WETH allowance delta mismatch",
        )
        row = state[WETH]
        after = read(
            {WETH: dict(row, storage=row["storage"] | {k: word(v) for k, v in writes.items()})}
        )
    return dict(
        result, before=before, after=after, receipt=None, mode="LOCAL_CALLER_ASSUMPTION"
    )


def replay(path=FILE):
    wallet, token = json.loads(path.read_text())
    h = wallet["header"]
    state = mainnet.verified_alloc(wallet, BLOCK_HASH) | mainnet.verified_alloc(
        token, BLOCK_HASH
    )
    require(
        wallet["address"] == OWNER
        and token["address"] == WETH
        and state[OWNER]["code"] == "0x"
        and sandbox.local_roots(OWNER, state[OWNER])[0]
        == raw(wallet["proof"]["storageHash"], 32),
        "unexpected WETH sample",
    )
    imported = sandbox.import_alloc(sandbox.engine_path(), h, state)
    require(not imported["result"].get("blockException"), "import failure")
    state = snapshot.checked_alloc(state, imported)
    before = read(state)
    require(int(before["approval"]) > 0 and int(before["sender"]) > 0, "empty public sample")
    actions = assets.calls(WETH, OWNER, SPENDER)
    actions[WETH + "revokeRollback"] = dict(actions[WETH + "revoke"], rollback=True)
    plan = engine.prepare(
        OWNER, qty(state[OWNER]["nonce"]), qty(h["baseFeePerGas"]), calls=actions
    )
    start, step = engine.execute_step(
        h, engine.authorized_copy(state, OWNER, plan), plan, OWNER, "migration"
    )
    require(step["status"] == "SUCCESS", "migration failed")
    start[WETH] = state[WETH]
    ops = {}
    for name in ("direct", "rollback", "revoke", "revokeRollback"):
        expected = "ROLLED_BACK" if name.lower().endswith("rollback") else "SETTLED"
        out, ops[name] = assets.branch(h, start, plan, OWNER, WETH, SPENDER, name, expected)
        if name == "revoke":
            revoked = out
        if name == "revokeRollback":
            restored = out
    ops["use"] = use(h, start)
    ops["denied"] = use(h, revoked, True)
    ops["restoredUse"] = use(h, restored)
    require(ops["use"]["after"] == ops["restoredUse"]["after"], "allowance not restored")
    report = {
        "source": "PUBLIC_PROOFS",
        "block": qty(h["number"]),
        "hash": BLOCK_HASH,
        "chain": 1,
        "executionChain": 31337,
        "mainnetRoot": h["stateRoot"],
        "localRoot": imported["result"]["stateRoot"],
        "proofScope": statement.proof_scope(state),
        "address": OWNER,
        "code": "0x",
        "base_fee_wei": qty(h["baseFeePerGas"]),
        "owner": OWNER,
        "spender": SPENDER,
        "receiver": RECEIVER,
        "token": WETH,
        "assumptions": "假设旧密钥授权。仅模拟代入 spender 的 WETH 调用，不验证其调用入口或订单，未签署或提交主网交易。",
        "migration": step,
        "assets": {"WETH": ops},
    }

    report["review"] = statement.review(report)
    return report


if __name__ == "__main__":
    print(json.dumps(statement.exact(replay()), ensure_ascii=False, indent=2))
