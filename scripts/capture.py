"""Capture the public block and the R001 cross-check without overwriting an archive."""

import argparse
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from email.parser import BytesParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

URL = "https://rpc.hegota-devnet-0.ethpandaops.io/"
BLOCK = "0xe804329ace03fbc00976dff7ce0e5d1142fe95dc8a770f322bfca0d0e70c6e68"
SAMPLE = "0x07bca45e7307f34a83d773454dc785b63dd924cfd8d74891c34e4300fe92c9da"


ROUTES = {
    "geth": "lighthouse-geth-1",
    "nimbus": "teku-nimbusel-1",
    "erigon": "lighthouse-erigon-1",
}


def fetch(method, *params, route=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    cmd = ["curl", "-fsS", "--max-time", "45", "-H", "Content-Type: application/json"]
    provenance = {}
    if route:
        cmd += ["-H", "X-ERPC-Skip-Cache-Read: true", "-H", f"X-ERPC-Use-Upstream: *-{route}.*"]
    cmd += ["--data", json.dumps(request, separators=(",", ":")), URL]
    with NamedTemporaryFile() as headers:
        response = subprocess.check_output([cmd[0], "-D", headers.name, *cmd[1:]])
        info = BytesParser().parsebytes(headers.read().split(b"HTTP/")[-1].partition(b"\n")[2])
    if route:
        host = urlsplit(info.get("x-erpc-upstream", "")).hostname
        cache = info.get("x-erpc-cache")
        if host != f"rpc-{route}.srv.hegota-devnet-0.ethpandaops.io" or cache != "MISS":
            raise ValueError(f"{method}: unconfirmed route {host}, cache={cache}")
        provenance = {"upstream_host": host, "cache": cache}
    obj = json.loads(response)
    if obj.get("result") is None:
        raise ValueError(f"{method}: {obj.get('error', 'missing result')}")
    return (
        response,
        obj["result"],
        {
            "request": request,
            **provenance,
            "received_at": datetime.now(UTC).isoformat(),
            "sha256": hashlib.sha256(response).hexdigest(),
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--client", choices=ROUTES)
    args = parser.parse_args()
    out = args.destination
    route = ROUTES.get(args.client)
    if out.exists():
        parser.error("choose a new directory")
    blobs, entries = {}, {}

    def collect(name, *args):
        data, result, entry = fetch(*args, route=route)
        blobs[name], entries[name] = data, entry
        return result

    version = collect("client.json", "web3_clientVersion")
    chain = collect("chain.json", "eth_chainId")
    if int(chain, 16) != 705632405:
        raise ValueError("wrong chain")
    collect("genesis.json", "eth_getBlockByNumber", "0x0", False)
    block = collect("block.json", "eth_getBlockByNumber", "0x213e", True)
    if block["hash"] != BLOCK or block["transactions"][33]["hash"] != SAMPLE:
        raise ValueError("unexpected canonical block")
    receipts = collect("receipts.json", "eth_getBlockReceipts", "0x213e")
    if [r["transactionHash"] for r in receipts] != [t["hash"] for t in block["transactions"]]:
        raise ValueError("inconsistent block receipts")
    collect("transaction.json", "eth_getTransactionByHash", SAMPLE)
    collect("receipt.json", "eth_getTransactionReceipt", SAMPLE)
    if route:
        end_version = collect("client-end.json", "web3_clientVersion")
        if end_version != version or not version.lower().startswith(args.client + "/"):
            raise ValueError("unexpected or changed client version")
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
