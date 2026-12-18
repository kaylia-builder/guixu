"""Offline commands for the Research 001 archive."""

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .archive import verify
from .protocol import LEAN, SECP


def describe(data, rows, index):
    tx, frames, gas, observed, entry_only = rows[index]
    receipt = data["receipts"][index]
    return {
        "index": index,
        "hash": "0x" + tx.tx_hash.hex(),
        "signature_hash": "0x" + tx.signature_hash.hex(),
        "witness_hash": "0x" + tx.witness_hash.hex(),
        "sender": "0x" + tx.sender.hex(),
        "nonce": tx.nonce,
        "proof": {LEAN: "leanSPHINCS", SECP: "secp256k1"}.get(tx.frames[0].target, "other"),
        "rpc_status_block": receipt.get("status"),
        "rpc_status_single": data["receipt"].get("status") if index == 33 else None,
        "frames": [
            {
                "mode": f.mode.name,
                "flags": f.flags,
                "target": None if f.target is None else "0x" + f.target.hex(),
                "value": f.value,
                "input_bytes": len(f.data),
                "encoded_bytes": f.size,
                "execution_limit": f.execution,
                "state_limit": f.state,
                "execution": r.execution,
                "state": r.state,
                "status": r.status,
            }
            for f, r in zip(tx.frames, frames, strict=True)
        ],
        "settlement": asdict(gas),
        "refund_evidence": "entry-only transfer" if entry_only else "unknown (bounded)",
        "computed_gas": gas.total,
        "observed_gas": observed,
        "gas_verdict": gas.verdict(observed),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "inspect"))
    parser.add_argument("--archive", type=Path, default=Path("fixtures/8510"))
    parser.add_argument(
        "--index", type=int, default=33, help="zero-based transaction index for inspect"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        data, rows = verify(args.archive)
        report = [describe(data, rows, i) for i in range(len(rows))]
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
        print(f"archive verification failed: {exc}", file=sys.stderr)
        return 1
    if args.command == "verify":
        counts = Counter(item["gas_verdict"] for item in report)
        if args.json:
            print(
                json.dumps(
                    {"block": 8510, "roots_verified": True, "transactions": report}, indent=2
                )
            )
        else:
            print(
                f"hegota-devnet-0 / 8510   {len(rows)} hashes verified · transaction and receipt roots match"
            )
            print(" #  verifier       RLP bytes   calculated   observed   result")
            for r in report:
                g = r["settlement"]
                value = (
                    r["computed_gas"]
                    if r["computed_gas"] is not None
                    else f"{g['minimum']}..{g['maximum']}"
                )
                print(
                    f"{r['index']:2}  {r['proof']:13} {g['content_bytes']:9,} {value:>12} {r['observed_gas']:10,}   {r['gas_verdict']}"
                )
            print("Gas:", dict(counts))
        return 1 if counts["FAIL"] else 2 if counts["INCONCLUSIVE"] else 0

    if not 0 <= args.index < len(report):
        parser.error("index outside archived block")
    row = report[args.index]
    if args.json:
        print(json.dumps(row, indent=2))
    else:
        print(f"8510 / #{args.index}   {row['proof']}   {row['hash']}")
        print("Signature hash", row["signature_hash"])
        print("Witness hash  ", row["witness_hash"])
        print("Mode       RLP bytes   Execution   State   Frame status")
        for f in row["frames"]:
            print(
                f"{f['mode']:9} {f['encoded_bytes']:9,} {f['execution']:11,} {f['state']:7,} {f['status']:14}"
            )
        print(
            "Top-level RPC status (display only): block",
            row["rpc_status_block"],
            "/ single",
            row["rpc_status_single"] or "unavailable",
        )
        g = row["settlement"]
        print(
            f"Before refund: {g['intrinsic']:,} intrinsic + {g['frame_execution']:,} execution + {g['state']:,} state = {g['before_refund']:,}"
        )
        print(f"Data floor: 12,000 + 64 × {g['content_bytes']:,} = {g['floor']:,}")
        print(
            f"Settlement range: {g['minimum']:,}..{g['maximum']:,}   RPC: {row['observed_gas']:,}   {row['gas_verdict']}"
        )
    return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}[row["gas_verdict"]]


if __name__ == "__main__":
    sys.exit(main())
