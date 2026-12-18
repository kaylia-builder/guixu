"""Capture the public block and the R001 cross-check without overwriting an archive."""

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

URL = "https://rpc.hegota-devnet-0.ethpandaops.io/"
BLOCK = "0xe804329ace03fbc00976dff7ce0e5d1142fe95dc8a770f322bfca0d0e70c6e68"
SAMPLE = "0x07bca45e7307f34a83d773454dc785b63dd924cfd8d74891c34e4300fe92c9da"


def fetch(method, *params):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = subprocess.check_output(
        [
            "curl",
            "-fsS",
            "--max-time",
            "45",
            "-H",
            "Content-Type: application/json",
            "--data",
            json.dumps(request, separators=(",", ":")),
            URL,
        ]
    )
    obj = json.loads(response)
    if obj.get("result") is None:
        raise ValueError(f"{method}: {obj.get('error', 'missing result')}")
    return (
        response,
        obj["result"],
        {
            "request": request,
            "received_at": datetime.now(UTC).isoformat(),
            "sha256": hashlib.sha256(response).hexdigest(),
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    out = parser.parse_args().destination
    if out.exists():
        parser.error("choose a new directory")
    blobs, entries = {}, {}

    def collect(name, *args):
        data, result, entry = fetch(*args)
        blobs[name], entries[name] = data, entry
        return result

    chain = collect("chain.json", "eth_chainId")
    if int(chain, 16) != 705632405:
        raise ValueError("wrong chain")
    collect("client.json", "web3_clientVersion")
    collect("genesis.json", "eth_getBlockByNumber", "0x0", False)
    block = collect("block.json", "eth_getBlockByNumber", "0x213e", True)
    if block["hash"] != BLOCK or block["transactions"][33]["hash"] != SAMPLE:
        raise ValueError("unexpected canonical block")
    receipts = collect("receipts.json", "eth_getBlockReceipts", "0x213e")
    if [r["transactionHash"] for r in receipts] != [t["hash"] for t in block["transactions"]]:
        raise ValueError("inconsistent block receipts")
    collect("transaction.json", "eth_getTransactionByHash", SAMPLE)
    collect("receipt.json", "eth_getTransactionReceipt", SAMPLE)
    manifest = {
        "network": "hegota-devnet-0",
        "eip8141": "2a8d5a46",
        "rpc": URL,
        "files": entries,
    }
    out.mkdir()
    for name, data in blobs.items():
        (out / name).write_bytes(data)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Captured {len(receipts)} transactions in {out}")


if __name__ == "__main__":
    main()
