"""Offline frame accounting and receipt analysis for block 8510."""

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .archive import verify
from .clients import client_report, print_clients
from .compare import compare, read_receipt, render
from .protocol import LEAN, SECP, qty
from .receipts import analyze


def describe(data, rows, index):
    tx, frames, gas, observed, entry_only = rows[index]
    receipt = data["receipts"][index]
    outcomes = analyze(tx.frames, frames)
    block_status = receipt.get("status")
    single_status = data["receipt"].get("status") if index == 33 else None
    comparison = "UNAVAILABLE"
    if block_status is not None and single_status is not None:
        comparison = "MATCH" if qty(block_status) == qty(single_status) else "DIFFERENT"
    return {
        "index": index,
        "hash": "0x" + tx.tx_hash.hex(),
        "signature_hash": "0x" + tx.signature_hash.hex(),
        "witness_hash": "0x" + tx.witness_hash.hex(),
        "sender": "0x" + tx.sender.hex(),
        "nonce": tx.nonce,
        "proof": {LEAN: "leanSPHINCS", SECP: "secp256k1"}.get(tx.frames[0].target, "other"),
        "rpc_status_block": block_status,
        "rpc_status_single": single_status,
        "rpc_status_comparison": comparison,
        "business_outcome": "UNKNOWN",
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
                **asdict(outcome),
            }
            for f, r, outcome in zip(tx.frames, frames, outcomes, strict=True)
        ],
        "settlement": asdict(gas),
        "refund_evidence": "entry-only transfer" if entry_only else "unknown (bounded)",
        "computed_gas": gas.total,
        "observed_gas": observed,
        "gas_verdict": gas.verdict(observed),
    }


def summarize(report):
    batches = [
        (row["index"], frame["failed_at"])
        for row in report
        for i, frame in enumerate(row["frames"])
        if frame["batch_start"] == i
    ]
    return {
        "atomic_batches": len(batches),
        "rolled_back_batches": sum(failure is not None for _, failure in batches),
        "batch_rollback_indices": sorted(
            {tx for tx, failure in batches if failure is not None}
        ),
        "rpc_status_comparisons": sum(
            row["rpc_status_comparison"] != "UNAVAILABLE" for row in report
        ),
        "rpc_status_difference_indices": [
            row["index"] for row in report if row["rpc_status_comparison"] == "DIFFERENT"
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "inspect", "compare", "clients"))
    parser.add_argument(
        "--archive", type=Path, help="archive folder, or parent of client archives for clients"
    )
    parser.add_argument(
        "--index",
        type=int,
        default=33,
        help="zero-based transaction index for inspect or compare",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--against", type=Path, help="candidate receipt JSON for compare")
    args = parser.parse_args()
    if args.against and args.command != "compare":
        parser.error("--against requires compare")
    if args.command == "compare" and args.index != 33 and not args.against:
        parser.error(
            "only index 33 has an archived single receipt, supply --against for other indices"
        )
    try:
        if args.command == "clients":
            results = client_report(args.archive or Path("fixtures/clients"))
            if args.json:
                print(json.dumps(results, indent=2))
            else:
                print_clients(results)
            return 0
        data, rows = verify(args.archive or Path("fixtures/8510"))
        if args.command == "compare":
            if not 0 <= args.index < len(rows):
                parser.error("index outside archived block")
            candidate = read_receipt(args.against) if args.against else data["receipt"]
            comparison = compare(data["receipts"][args.index], candidate)
            if args.json:
                print(json.dumps(comparison, indent=2))
            else:
                render(comparison)
            return 0 if comparison["receipt_bytes_equal"] else 1
        report = [describe(data, rows, i) for i in range(len(rows))]
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
        print(f"{args.command} failed: {exc}", file=sys.stderr)
        return 1
    if args.command == "verify":
        summary = summarize(report)
        counts = Counter(item["gas_verdict"] for item in report)
        if args.json:
            print(
                json.dumps(
                    {
                        "block": 8510,
                        "roots_verified": True,
                        "receipt_summary": summary,
                        "transactions": report,
                    },
                    indent=2,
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
            print(
                f"Atomic batches: {summary['atomic_batches']} · rolled back: {summary['rolled_back_batches']} · transaction indices: {summary['batch_rollback_indices']}"
            )
            print(
                f"RPC status pairs: {summary['rpc_status_comparisons']} · different at: {summary['rpc_status_difference_indices']}"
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
        print(
            " #  Mode       RLP bytes   Exec gas   State   Status        Batch   Rollback      Failed at"
        )
        for i, f in enumerate(row["frames"]):
            batch = f["batch_start"] if f["batch_start"] is not None else "-"
            failure = f["failed_at"] if f["failed_at"] is not None else "-"
            print(
                f"{i:2}  {f['mode']:9} {f['encoded_bytes']:9,} {f['execution']:10,} {f['state']:7,}   "
                f"{f['execution_status']:12} {batch:>5}   {f['rollback_scope']:13} {failure}"
            )
        print(
            "Top-level RPC status (display only): block",
            row["rpc_status_block"],
            "/ single",
            row["rpc_status_single"] or "—",
            row["rpc_status_comparison"],
        )
        print("Business outcome: UNKNOWN (no state replay)")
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
