"""Check the pinned public block offline. No endpoint is needed for verification."""

import hashlib
import json
from pathlib import Path

import rlp
from trie import HexaryTrie

from .gas import entry_only_transfer, settle
from .protocol import CHAIN, FrameReceipt, Transaction, encode_receipt, logs_bloom, qty, raw

GENESIS = "0x5007c225d6a8656c8d3e01ec3cfa9823490b8df1f5e3835999162d7bfc48a758"
BLOCK = "0xe804329ace03fbc00976dff7ce0e5d1142fe95dc8a770f322bfca0d0e70c6e68"
TX_ROOT = "0xf8823c6bed9b1aaff5508fd619ee4ea822697a2d6bad8ed4ff1bc3cd1666cc3e"
RECEIPT_ROOT = "0x583203c9c33cd3fec3e16fc91e6344b656f72534d1cdfd69b674a76bc744b56b"
SAMPLE = "0x07bca45e7307f34a83d773454dc785b63dd924cfd8d74891c34e4300fe92c9da"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def load(folder: Path):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    check(
        manifest["network"] == "hegota-devnet-0" and manifest["eip8141"] == "2a8d5a46",
        "profile mismatch",
    )
    results = {}
    keys = ["chain", "genesis", "block", "receipts", "client", "transaction", "receipt"]
    if "client-end.json" in manifest["files"]:
        keys.append("client-end")
    for key in keys:
        name = key + ".json"
        data = (folder / name).read_bytes()
        record = manifest["files"][name]
        check(
            hashlib.sha256(data).hexdigest() == record["sha256"], f"{name}: checksum mismatch"
        )
        obj = json.loads(data)
        check(
            obj["jsonrpc"] == "2.0" and obj["id"] == record["request"]["id"],
            f"{name}: RPC envelope mismatch",
        )
        results[key] = obj["result"]
    check(
        qty(results["chain"]) == CHAIN and results["genesis"]["hash"] == GENESIS,
        "network mismatch",
    )
    return results


def parse_pair(obj, receipt, index):
    for record in (obj, receipt):
        check(
            record["blockHash"] == BLOCK and qty(record["blockNumber"]) == 8510, "wrong block"
        )
        check(
            qty(record["transactionIndex"]) == index and qty(record["type"]) == 6,
            "index/type mismatch",
        )
    tx = Transaction.parse(obj)
    check(
        tx.tx_hash == raw(obj["hash"], 32) == raw(receipt["transactionHash"], 32),
        f"hash mismatch at {index}",
    )
    frames = [FrameReceipt.parse(f) for f in receipt["frameReceipts"]]
    check(len(frames) == len(tx.frames), "frame count mismatch")
    return tx, frames


def verify(folder: Path):
    data = load(folder)
    block = data["block"]
    check(block["hash"] == BLOCK and qty(block["number"]) == 8510, "unexpected block")
    coinbase = raw(block["miner"], 20)
    tx_trie, receipt_trie = HexaryTrie({}), HexaryTrie({})
    rows = []
    cumulative = 0
    bloom = 0
    pairs = zip(block["transactions"], data["receipts"], strict=True)
    for i, (obj, receipt) in enumerate(pairs):
        tx, frames = parse_pair(obj, receipt, i)
        bloom |= logs_bloom(log for frame in frames for log in frame.logs)
        key = rlp.encode(i)
        tx_trie[key] = tx.encode()
        receipt_trie[key] = encode_receipt(receipt, frames)
        entry_only = entry_only_transfer(tx, frames, coinbase)
        gas = settle(tx, frames, refund_counter=0 if entry_only else None)
        observed = qty(receipt["gasUsed"])
        cumulative += observed
        check(
            cumulative == qty(receipt["cumulativeGasUsed"]), f"cumulative gas mismatch at {i}"
        )
        rows.append((tx, frames, gas, observed, entry_only))
    check(
        bloom.to_bytes(256, "big") == raw(block["logsBloom"], 256), "block logs bloom mismatch"
    )
    check(cumulative == qty(block["gasUsed"]), "block gas mismatch")
    check(
        tx_trie.root_hash == raw(block["transactionsRoot"]) == raw(TX_ROOT),
        "transaction root mismatch",
    )
    check(
        receipt_trie.root_hash == raw(block["receiptsRoot"]) == raw(RECEIPT_ROOT),
        "receipt root mismatch",
    )

    # The two RPC routes provide different aliases and may derive different top-level statuses.
    tx, frames = parse_pair(data["transaction"], data["receipt"], 33)
    check(tx.tx_hash == raw(SAMPLE) and tx == rows[33][0], "single transaction differs")
    check(
        encode_receipt(data["receipt"], frames) == receipt_trie[rlp.encode(33)],
        "single receipt differs",
    )
    check(qty(data["receipt"]["gasUsed"]) == rows[33][3], "single receipt gas mismatch")
    return data, rows
