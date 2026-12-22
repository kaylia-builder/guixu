"""Offline, immutable public examples. Re-check all proofs and import before each run."""

import json
from pathlib import Path

from . import fork_plan, mainnet, public_allowance, public_nft, sandbox, snapshot, token_ops
from .migration import require
from .protocol import qty, raw

ROOT = Path("fixtures/mainnet")
BLOCKS = {
    26679768: "0xbddafbcefb593cf84d8142c62aa1ec89b765838563f7ff0b0f9b0791537e960b",
    26679832: "0x4a2dfcafc619572a4ed794a7ae21dc297200d44326efb931d40b09ee96adffb7",
    26678905: public_nft.BLOCK_HASH,
    26678937: public_allowance.BLOCK_HASH,
}
SAMPLES = {
    "core": (26679768, "core", "ETH 和 WETH · 8 项主网查询"),
    "usdc": (26679832, "usdc", "USDC · 有限额度"),
    "weth-limited": (26679832, "weth-limited", "WETH · 有限额度"),
    "erc721": (26679832, "erc721", "ERC-721 #1123 · 单枚授权"),
    "erc1155": (26679832, "erc1155", "ERC-1155 #590 · 全系列授权"),
    "bayc": (26678905, "bayc", "BAYC #518 · 全系列授权"),
    "weth-unlimited": (26678937, "allowance", "WETH · 无限额度"),
}


# These four samples share a header. The expected request and holder bind the
# selected example even if two valid proof archives have been interchanged.
SUBJECTS = {
    "usdc": [
        "0xdb52809d12f9200f767dcc77520e04190bfa68b5",
        "ERC-20",
        "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        None,
        "allowance",
        "0xb4769e9c5be31199a25ecd1b0c6609183fa72521",
    ],
    "weth-limited": [
        "0xf4792f0c8307634c9f9f9547502f97bb6fc79378",
        "ERC-20",
        "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
        None,
        "allowance",
        "0x0fef9e88a7b76bcdbf451780c6774fe32965ee98",
    ],
    "erc721": [
        "0x7cfd98500ec866b7df3dac37c98847e4a80a3467",
        "ERC-721",
        "0xdd2bf86efef5c67f16ca43fd2db63be63729987a",
        "1123",
        "single",
        "0x3db776a838004798054283f9dbdffa6762bf3058",
    ],
    "erc1155": [
        "0x7a08e0799c228fbe8ba00a4583157eb7014a20e5",
        "ERC-1155",
        "0x33fd426905f149f8376e227d0c9d3340aad17af1",
        "590",
        "all",
        "0x1e0049783f008a0085193e00003d00cd54003c71",
    ],
}


def load(key, progress):
    number, name, title = SAMPLES[key]
    progress("正在离线核验公开样本的区块和存储证明")
    data = json.loads((ROOT / str(number) / (name + ".json")).read_text())
    legacy = isinstance(data, list)
    require(legacy == (key in ("bayc", "weth-unlimited")), "unexpected sample format")
    rows = data if legacy else data["snapshots"]
    provider = "PublicNode" if legacy else "dRPC"
    h = rows[0]["header"]
    owner = rows[0]["address"]
    require(qty(h["number"]) == number, "unexpected sample height")
    if key in SUBJECTS:
        item = data["item"]
        require(
            [
                owner,
                item["standard"],
                item["contract"],
                item["tokenId"],
                item["permission"],
                item["operator"],
            ]
            == SUBJECTS[key],
            "unexpected sample subject",
        )
    state = {}
    for row in rows:
        require(row["address"] not in state and h == row["header"], "mixed proof scopes")
        state.update(mainnet.verified_alloc(row, BLOCKS[number]))
    require(
        state[owner]["code"] == "0x"
        and not state[owner]["storage"]
        and sandbox.local_roots(owner, state[owner])[0]
        == raw(rows[0]["proof"]["storageHash"], 32),
        "plain EOA required",
    )
    progress("正在重算局部状态根并重放公开样本")
    imported = sandbox.import_alloc(sandbox.engine_path(), h, state)
    require(not imported["result"].get("blockException"), "import failed")
    state = snapshot.checked_alloc(state, imported)
    verified = []
    if key == "core":
        require(owner == "0x" + "0" * 36 + "dead", "unexpected sample")
        plan = fork_plan.default_plan(1, owner)
        queries = [{"to": q["to"], "data": q["data"]} for q in plan]
        labels = [q["label"] for q in plan]
        values = data["refs"]
    else:
        if key == "bayc":
            unit = token_ops.asset("ERC-721", public_nft.TOKEN, "518", public_nft.OPERATOR)
            require(owner == public_nft.OWNER, "unexpected sample")
            refs = {
                "owner": owner,
                "sender": "1",
                "receiver": "0",
                "approved": "0",
                "operator": "1",
            }
        elif key == "weth-unlimited":
            unit = token_ops.asset(
                "ERC-20", public_allowance.WETH, None, public_allowance.SPENDER
            )
            require(owner == public_allowance.OWNER, "unexpected sample")
            refs = {
                "sender": str(6900000000000000000),
                "receiver": "0",
                "approval": str(2**256 - 1),
            }
        else:
            item = data["item"]
            unit = token_ops.asset(
                item["standard"],
                item["contract"],
                item["tokenId"],
                item["operator"],
                single=item["permission"] == "single",
            )
            if unit["standard"] == "ERC-20":
                unit["includeDecimals"] = True
            require(
                unit == item and provider == data["provider"], "unexpected sample interface"
            )
            refs = data["refs"]
        views = token_ops.views(unit, owner)
        require(set(views) == set(refs), "sample view mismatch")
        queries = list(views.values())
        labels = [unit["symbol"] + " · " + k for k in views]
        values = [mainnet.word(refs[k]) for k in views]
        before = token_ops.read(h, state, owner, unit)
        require(
            token_ops.holds(unit, before, owner) and token_ops.has_grant(unit, before),
            "inactive example",
        )
        verified.append({"item": unit, "before": before})
    results = token_ops.execute(h, state, owner, queries)
    for result, value in zip(results, values, strict=True):
        require(
            not result["error"] and raw(result["value"], 32) == raw(value, 32),
            "sample view mismatch",
        )
    return {
        "source": "PUBLIC_ARCHIVE",
        "provider": provider,
        "sample": key,
        "sampleTitle": title,
        "address": owner,
        "header": h,
        "alloc": state,
        "root": imported["result"]["stateRoot"],
        "queries": queries,
        "labels": labels,
        "values": values,
        "proofRetries": [],
        "proofStats": {"requests": 0, "reused": 0, "elapsedMs": 0},
        "inventory": {
            "status": "ARCHIVE",
            "verified": verified,
            "unknown": [],
            "legacy": legacy,
        },
    }
