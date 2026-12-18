"""R02: compare independently routed RPC captures against pinned block commitments."""

import json
from datetime import datetime
from itertools import combinations
from pathlib import Path

from .archive import BLOCK, SAMPLE, check, verify
from .compare import compare
from .receipts import analyze

REQUESTS = {
    "client": ("web3_clientVersion", []),
    "chain": ("eth_chainId", []),
    "genesis": ("eth_getBlockByNumber", ["0x0", False]),
    "block": ("eth_getBlockByNumber", ["0x213e", True]),
    "receipts": ("eth_getBlockReceipts", ["0x213e"]),
    "transaction": ("eth_getTransactionByHash", [SAMPLE]),
    "receipt": ("eth_getTransactionReceipt", [SAMPLE]),
    "client-end": ("web3_clientVersion", []),
}


def identity(folder, data):
    files = json.loads((folder / "manifest.json").read_bytes())["files"]
    version = data["client"]
    check(isinstance(version, str), "invalid client version")
    check(version == data.get("client-end"), "missing or changed client version")
    family = version.split("/")[0].lower()
    marker = {"erigon": "erigon", "geth": "geth", "nimbus": "nimbusel"}.get(family)
    check(marker and "/" in version, "unrecognized execution client")
    host = files["client.json"]["upstream_host"]
    check(
        f"-{marker}-" in host and host.endswith(".srv.hegota-devnet-0.ethpandaops.io"),
        "client/route mismatch",
    )
    stamps = []
    for key, (method, params) in REQUESTS.items():
        record = files[key + ".json"]
        check(
            record["upstream_host"] == host and record["cache"] == "MISS",
            f"{key}: cached or mixed upstream",
        )
        req = record["request"]
        check(req["method"] == method and req["params"] == params, f"{key}: wrong request")
        stamps.append(datetime.fromisoformat(record["received_at"]))
    check(all(stamp.tzinfo for stamp in stamps), "timestamps must include timezone")
    check(stamps == sorted(stamps), "client versions must bracket capture")
    return family, host


def client_report(root: Path):
    sources = {}
    clients = {}
    folders = sorted(root.glob("*/manifest.json"))
    check(len(folders) >= 2, "need at least two independently routed archives")
    for manifest in folders:
        folder = manifest.parent
        data, rows = verify(folder)
        family, host = identity(folder, data)
        check(family not in clients, "duplicate client family")
        check(host not in {info["upstream"] for info in clients.values()}, "duplicate upstream")
        rollback = []
        for i, (tx, frames, gas, observed, _) in enumerate(rows):
            check(gas.verdict(observed) == "PASS", f"{family} #{i}: gas not confirmed")
            if any(o.rollback_scope == "BATCH" for o in analyze(tx.frames, frames)):
                rollback.append(i)
        sources[family] = data
        clients[family] = {
            "version": data["client"],
            "upstream": host,
            "verified_transactions": len(rows),
            "reported_state_root": data["block"]["stateRoot"],
            "single_transaction_matches_block_object": data["transaction"]
            == data["block"]["transactions"][33],
            "single_receipt_matches_block_object": data["receipt"] == data["receipts"][33],
            "rollback_indices": rollback,
            "single_status": data["receipt"].get("status"),
            "single_rpc_differences": compare(data["receipts"][33], data["receipt"])[
                "rpc_differences"
            ],
        }

    pairs = []
    for first, second in combinations(sources, 2):
        left, right = sources[first], sources[second]
        check(
            left["block"]["stateRoot"] == right["block"]["stateRoot"],
            "reported state root mismatch",
        )
        differences = {}
        keys = set()
        frame_keys = set()
        for i, (a, b) in enumerate(zip(left["receipts"], right["receipts"], strict=True)):
            result = compare(a, b)
            check(result["receipt_bytes_equal"], f"{first}/{second} #{i}: receipt mismatch")
            if result["rpc_differences"] or result["execution_keys_differ"]:
                differences[str(i)] = {
                    "rpc": result["rpc_differences"],
                    "execution_keys_differ": result["execution_keys_differ"],
                }
            x, y = (source["block"]["transactions"][i] for source in (left, right))
            keys.update(x.keys() ^ y.keys())
            for fx, fy in zip(x["frames"], y["frames"], strict=True):
                frame_keys.update(fx.keys() ^ fy.keys())
        pairs.append(
            {
                "clients": [first, second],
                "matching_receipts": len(left["receipts"]),
                "rpc_differences": differences,
                "transaction_key_differences": sorted(keys),
                "frame_key_differences": sorted(frame_keys),
                "single_rpc_differences": compare(left["receipt"], right["receipt"])[
                    "rpc_differences"
                ],
            }
        )
    return {"block_hash": BLOCK, "clients": clients, "pairs": pairs}


def print_clients(report):
    print("Block 8510 ·", report["block_hash"])
    for item in report["clients"].values():
        print(
            item["version"],
            "·",
            item["verified_transactions"],
            "verified · rollback",
            item["rollback_indices"],
        )
    for pair in report["pairs"]:
        print(
            " / ".join(pair["clients"]),
            "·",
            pair["matching_receipts"],
            "matching receipts ·",
            len(pair["rpc_differences"]),
            "block RPC differences · single RPC differences",
            pair["single_rpc_differences"],
        )
        print(
            "  Transaction keys:",
            pair["transaction_key_differences"],
            "· frame keys:",
            pair["frame_key_differences"],
        )
