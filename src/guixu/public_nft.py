"""Pinned public ERC-721 sample. Operator context is an unsigned local message."""

import json
from pathlib import Path

from . import mainnet, portfolio, sandbox, snapshot, statement
from . import rehearsal as engine
from .assets import RECEIVER
from .mainnet import word
from .migration import require
from .protocol import digest, qty, raw

OWNER = "0x30bfb9d7f603172e0b02378501086c0352685855"
TOKEN = "0xbc4ca0eda7647a8ab7c2061c2e118a18a936f13d"
OPERATOR = "0x1e0049783f008a0085193e00003d00cd54003c71"
BLOCK_HASH = "0x2ed7a70d2c9873d774dfcb5be37a3657b27851d820b7bf2417ad947db566dbc7"
FILE = Path("fixtures/mainnet/26678905/bayc.json")


def query(signature, *args):
    return {
        "to": TOKEN,
        "data": "0x"
        + digest(signature.encode())[:4].hex()
        + "".join(word(str(a))[2:] for a in args),
    }


INDEX = query("tokenOfOwnerByIndex(address,uint256)", OWNER, 0)
REVOKE = query("setApprovalForAll(address,bool)", OPERATOR, 0)


def transfer(n):
    return query("transferFrom(address,address,uint256)", OWNER, RECEIVER, n)


def views(n):
    return [
        query("ownerOf(uint256)", n),
        query("balanceOf(address)", OWNER),
        query("balanceOf(address)", RECEIVER),
        query("getApproved(uint256)", n),
        query("isApprovedForAll(address,address)", OWNER, OPERATOR),
    ]


def execute(head, alloc, queries, caller=OWNER, probe=False):
    return portfolio.execute(
        {"header": head, "alloc": alloc, "caller": caller, "queries": queries},
        sandbox.engine_path().with_name("python"),
        probe=probe,
    )


ID = 518
ZERO = "0x" + "0" * 40


def load(path):
    wallet, contract = json.loads(path.read_text())
    h = wallet["header"]
    state = mainnet.verified_alloc(wallet, BLOCK_HASH) | mainnet.verified_alloc(
        contract, BLOCK_HASH
    )
    require(
        set(state) == {OWNER, TOKEN}
        and wallet["address"] == OWNER
        and contract["address"] == TOKEN,
        "wrong sample",
    )
    require(
        state[OWNER]["code"] == "0x"
        and sandbox.local_roots(OWNER, state[OWNER])[0]
        == raw(wallet["proof"]["storageHash"], 32),
        "unsupported owner",
    )
    require(
        digest(raw(state[TOKEN]["code"])).hex()
        == "0ba5e25e74d81bab327110c8d8b44320f50ad5c3e91a546a5c5a9b605cf653b3",
        "unsupported NFT",
    )
    imported = sandbox.import_alloc(sandbox.engine_path(), h, state)
    require(not imported["result"].get("blockException"), "import failed")
    return h, snapshot.checked_alloc(state, imported), imported["result"]["stateRoot"]


def normalize_wallet(state):
    # t8n shortens storage keys, whereas ProvenState requires exact bytes32.
    state[OWNER]["storage"] = {word(k): word(v) for k, v in state[OWNER]["storage"].items()}


def balances(h, state):
    results = execute(h, state, views(ID))
    require(all(not r["error"] for r in results), "unverified NFT state")
    owner, sender, receiver, approved, operator = [
        int.from_bytes(raw(r["value"], 32), "big") for r in results
    ]
    return {
        "owner": f"0x{owner:040x}",
        "sender": sender,
        "receiver": receiver,
        "approved": f"0x{approved:040x}",
        "operator": operator,
    }


def events(revoke):
    def log(signature, *topics, data="0x"):
        return {
            "address": TOKEN,
            "topics": [
                "0x" + digest(signature.encode()).hex(),
                *[word(str(t)) for t in topics],
            ],
            "data": data,
        }

    if revoke:
        return [log("ApprovalForAll(address,address,bool)", OWNER, OPERATOR, data=word("0"))]
    return [
        log("Approval(address,address,uint256)", OWNER, ZERO, ID),
        log("Transfer(address,address,uint256)", OWNER, RECEIVER, ID),
    ]


def message(h, state, caller, action, denied=False):
    # Only the collection executes. This does not exercise a marketplace or prove
    # that anyone can command the operator. All writes are confined to a copy.
    (result,) = execute(h, state, [action], caller, True)
    require("missing" not in result, "missing NFT dependency")
    if denied:
        require(
            result["error"] == "Revert" and not result["writes"] and not result["logs"],
            "revoked operator not rejected",
        )
        reason = b"ERC721: transfer caller is not owner nor approved"
        encoded = (
            bytes.fromhex("08c379a0")
            + (32).to_bytes(32, "big")
            + len(reason).to_bytes(32, "big")
            + reason.ljust(64, b"\0")
        )
        require(raw(result["value"]) == encoded, "unrelated revert reason")
        result["reason"] = reason.decode()
        return state, result
    require(
        result["error"] is None
        and result["value"] == "0x"
        and result["logs"] == events(action == REVOKE),
        "unexpected NFT call",
    )
    writes = result["writes"]
    require(
        set(writes) == {TOKEN} and writes[TOKEN].keys() <= state[TOKEN]["storage"].keys(),
        "unproven NFT write",
    )
    storage = state[TOKEN]["storage"] | {k: word(v) for k, v in writes[TOKEN].items()}
    return state | {TOKEN: dict(state[TOKEN], storage=storage)}, result


def signed(h, state, plan, name, action):
    rollback = name in ("rollback", "revokeRollback")
    projected, _ = message(h, state, OWNER, action)
    expected = state if rollback else projected
    tx = plan["assets"][name]
    wire = tx["wire"]
    before = engine.account(state, OWNER)
    price = qty(h["baseFeePerGas"])
    frame = wire["frames"][2]
    require(
        wire["sender"] == OWNER
        and qty(wire["nonce"]) == before["nonce"]
        and frame["target"] == TOKEN
        and frame["data"] == action["data"]
        and not any(qty(f["value"]) for f in wire["frames"]),
        "unexpected NFT input",
    )
    require(before["balance_wei"] >= tx["gas_limit"] * price, "insufficient gas")
    out, result = engine.transition(h, state, wire)
    require(not result["rejected"] and len(result["receipts"]) == 1, "NFT receipt missing")
    receipt = result["receipts"][0]
    raw(receipt["transactionHash"], 32)
    frames = receipt["frameReceipts"]
    require(
        receipt["payer"] == OWNER
        and [f["status"] for f in frames] == ["0x1"] * 3 + (["0x0"] if rollback else []),
        "NFT frames mismatch",
    )
    if rollback:
        require(qty(frames[-1]["gasUsed"]) == 1, "wrong rollback failure")
    require(
        [log for f in frames for log in f["logs"]]
        == ([] if rollback else events(action == REVOKE)),
        "NFT logs mismatch",
    )
    fee = qty(receipt["cumulativeGasUsed"]) * price
    after = engine.account(out, OWNER)
    require(
        0 < fee <= tx["gas_limit"] * price
        and after
        == dict(before, nonce=before["nonce"] + 1, balance_wei=before["balance_wei"] - fee),
        "payer mismatch",
    )
    require(
        set(out) == set(state)
        and all(
            engine.account(out, k) == engine.account(expected, k) for k in state if k != OWNER
        ),
        "NFT storage mismatch",
    )
    normalize_wallet(out)
    out[TOKEN] = expected[TOKEN]
    return out, {
        "receipt": receipt,
        "fee_wei": str(fee),
        "nonce": [before["nonce"], after["nonce"]],
        "postLocalRoot": result["stateRoot"],
        "gas_budget_wei": str(tx["gas_limit"] * price),
        "available_wei": str(before["balance_wei"]),
        "after": balances(h, out),
    }


def replay(path=FILE):
    h, state, root = load(path)
    before = balances(h, state)
    require(
        before == {"owner": OWNER, "sender": 1, "receiver": 0, "approved": ZERO, "operator": 1},
        "initial NFT or authorization mismatch",
    )
    (index,) = execute(h, state, [INDEX])
    require(not index["error"] and index["value"] == word(str(ID)), "owner index mismatch")
    actions = {
        "direct": transfer(ID),
        "rollback": transfer(ID),
        "revoke": REVOKE,
        "revokeRollback": REVOKE,
    }
    calls = {
        name: {
            "target": TOKEN,
            "data": q["data"],
            "offset": 1,
            "rollback": name in ("rollback", "revokeRollback"),
        }
        for name, q in actions.items()
    }
    plan = engine.prepare(
        OWNER, qty(state[OWNER]["nonce"]), qty(h["baseFeePerGas"]), calls=calls
    )
    migrated, step = engine.execute_step(
        h, engine.authorized_copy(state, OWNER, plan), plan, OWNER, "migration"
    )
    require(step["status"] == "SUCCESS", "conditional migration failed")
    normalize_wallet(migrated)
    migrated[TOKEN] = state[TOKEN]
    require(balances(h, migrated) == before, "migration changed NFT state")
    report = {
        "source": "PUBLIC_PROOFS",
        "chain": 1,
        "executionChain": 31337,
        "block": qty(h["number"]),
        "hash": BLOCK_HASH,
        "mainnetRoot": h["stateRoot"],
        "localRoot": root,
        "proofScope": statement.proof_scope(state),
        "address": OWNER,
        "code": "0x",
        "base_fee_wei": qty(h["baseFeePerGas"]),
        "collection": TOKEN,
        "tokenId": ID,
        "operatorAddress": OPERATOR,
        "receiver": RECEIVER,
        "migration": step,
        "before": before,
        "assumptions": "假设旧密钥授权，仅临时测试密钥。代入 operator 调用 NFT 合约，不验证市场订单、运营方控制权或调用入口。",
        "unknown": "非独立共识验证。无链上迁移或旧密钥失效结论。",
    }
    moved = dict(before, owner=RECEIVER, sender=0, receiver=1)
    for name, action in actions.items():
        output, item = signed(h, migrated, plan, name, action)
        report[name] = item
        if name == "revokeRollback":
            restored = output
        if name == "revoke":
            revoked = output
        require(
            item["after"]
            == {"direct": moved, "revoke": dict(before, operator=0)}.get(name, before),
            "NFT poststate mismatch",
        )
    for name, source, denied in [
        ("use", migrated, False),
        ("denied", revoked, True),
        ("restoredUse", restored, False),
    ]:
        out, result = message(h, source, OPERATOR, transfer(ID), denied)
        after = balances(h, out)
        require(
            after == (dict(before, operator=0) if denied else moved), "operator state mismatch"
        )
        report[name] = dict(result, after=after, receipt=None, mode="LOCAL_CALLER_ASSUMPTION")
    require(
        report["use"]["writes"] == report["restoredUse"]["writes"],
        "operator writes changed after rollback",
    )
    report["review"] = statement.review(report)
    return report


if __name__ == "__main__":
    print(json.dumps(statement.exact(replay()), ensure_ascii=False, indent=2))
