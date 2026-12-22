"""Verify archived frames or restore one Ethereum mainnet account locally."""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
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


def restore_command(argv):
    from .mainnet import capture
    from .sandbox import engine_path, restore

    parser = argparse.ArgumentParser(
        prog="guixu restore",
        description="Verify a single account and import it into Bogota without transactions.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("address", nargs="?", help="public mainnet address")
    source.add_argument("--snapshot", type=Path, help="verify a saved snapshot offline")
    parser.add_argument("--rpc", help="read-only mainnet endpoint (or GUIXU_RPC_URL)")
    parser.add_argument("--block", help="mainnet block number, defaults to finalized")
    parser.add_argument(
        "--slot", action="append", help="storage slot, decimal or 0x, repeatable"
    )
    parser.add_argument("--expect-hash", help="independently sourced block hash")
    parser.add_argument("--evm", type=Path, help="path to the Hegotá ethereum-spec-evm")
    parser.add_argument(
        "--out", required=True, type=Path, help="new directory for proof and state"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.snapshot and (args.rpc or args.block or args.slot):
        parser.error("--snapshot cannot be combined with live RPC options")
    url = args.rpc or os.getenv("GUIXU_RPC_URL")
    if not args.snapshot and not url:
        parser.error("provide --rpc or GUIXU_RPC_URL for a live address")
    try:
        if args.out.exists():
            raise ValueError("choose a new output directory")
        engine = engine_path(args.evm)
        if args.snapshot:
            snapshot = json.loads(args.snapshot.read_text())
        else:
            snapshot = capture(
                url, args.address, args.block or "finalized", args.slot or [], args.expect_hash
            )
        report = restore(snapshot, engine, args.out, args.expect_hash)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OverflowError,
        AttributeError,
    ) as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Mainnet #{report['block']} · {report['address']} → Bogota")
        print(
            f"{report['status']} · {report['balance_wei']} wei · nonce {report['nonce']} · "
            f"code {report['code_bytes']} bytes · {len(report['verified_slots'])} slots"
        )
        if not report["storage_complete"]:
            print("PARTIAL storage: only the requested slots were restored.")
        if report["delegate_not_loaded"]:
            print("Delegate not loaded:", report["delegate_not_loaded"])
        if not report["expected_hash_checked"]:
            print("Block hash from snapshot or RPC, no independent hash supplied.")
        print("Single account only. No dependent contracts or transactions executed.")
        print(args.out / "report.json")
    return 0


def print_unknown_balances(report):
    for row in report["checks"]:
        info = row.get("balance_check")
        if info and info["balance_raw"] is None:
            print(f"{row['to']} · {info['reason']} · balance unknown")


def portfolio_command(argv):
    from .portfolio import replay

    parser = argparse.ArgumentParser(
        prog="guixu portfolio",
        description="Replay the listed contract queries in a saved proof bundle offline.",
    )
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--expect-hash", required=True, help="independent mainnet block hash")
    parser.add_argument("--out", required=True, type=Path, help="new output directory")
    parser.add_argument(
        "--eels-python", type=Path, default=Path(".guixu/eels/.venv/bin/python")
    )
    args = parser.parse_args(argv)
    try:
        report = replay(args.bundle, args.expect_hash, args.eels_python, args.out)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OverflowError,
        AttributeError,
    ) as exc:
        print(f"portfolio failed: {exc}", file=sys.stderr)
        return 1
    print(f"Mainnet #{report['block']} · {report['address']} → Bogota")
    print(
        f"Listed calls only · {report['matched']} matched · "
        f"{report['mismatched']} mismatched · {report['unverified']} unverified"
    )
    print_unknown_balances(report)
    print(args.out / "report.json")
    if report["mismatched"]:
        return 1
    return 3 if report["unverified"] else 0


def fork_command(argv):
    from .fork import run_fork

    parser = argparse.ArgumentParser(
        prog="guixu fork",
        description="Compare pinned RPC reads with an ephemeral Anvil fork. Mainnet adds verified Bogota replay.",
    )
    parser.add_argument("address", help="public address")
    parser.add_argument("--chain-id", required=True, type=int, choices=(1, 10, 8453, 42161))
    parser.add_argument("--rpc", required=True, help="public RPC URL passed to Anvil")
    parser.add_argument("--proof-rpc", help="optional eth_getProof provider for mainnet")
    parser.add_argument("--block", required=True, type=int)
    parser.add_argument("--expect-hash", required=True)
    parser.add_argument(
        "--plan", type=Path, help="replace the built-in calls with a chain-specific JSON list"
    )
    parser.add_argument("--out", required=True, type=Path, help="new output directory")
    parser.add_argument(
        "--eels-python", type=Path, default=Path(".guixu/eels/.venv/bin/python")
    )
    args = parser.parse_args(argv)
    if args.proof_rpc and args.chain_id != 1:
        parser.error("--proof-rpc is only supported for chain 1")
    try:
        report = run_fork(
            args.rpc,
            args.chain_id,
            args.address,
            args.plan,
            args.block,
            args.expect_hash,
            args.eels_python,
            args.out,
            args.proof_rpc,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OverflowError,
        AttributeError,
    ) as exc:
        print(f"fork failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"Chain {args.chain_id} · #{args.block} · RPC + Anvil"
        + (" + verified Bogota" if report["bogota"] else " · EVM getters only")
    )
    print(
        f"Account matched · {report['matched']} calls matched · "
        f"{report['mismatched']} mismatched · {report['unverified']} unverified"
    )
    print_unknown_balances(report)
    print(args.out / "fork.json")
    if report["mismatched"]:
        return 1
    return 3 if report["unverified"] else 0


def migration_command(argv):
    from .migration import run

    parser = argparse.ArgumentParser(
        prog="guixu migrate-local",
        description="Test a fresh local EOA switching to leanSPHINCS in Bogota. No network.",
    )
    parser.add_argument(
        "--out", type=Path, help="new directory (default .guixu/reports/<UTC run>)"
    )
    args = parser.parse_args(argv)
    if args.out is None:
        args.out = Path(".guixu/reports") / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    try:
        report = run(args.out)
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"migration failed: {exc}", file=sys.stderr)
        return 1
    print(f"PASS · local chain {report['chain']} · {report['address']}")
    print("leanSPHINCS sent 0.01 test ETH. Old key and unrelated PQ key rejected.")
    print("Atomic rollback, delegation controls and balances verified.")
    print(args.out / "migration.json")
    print(args.out / "report.html")
    return 0


def snapshot_command(argv):
    from .sandbox import engine_path
    from .snapshot import check_snapshot

    parser = argparse.ArgumentParser(
        prog="guixu check-snapshot", description="Check a pinned wallet in EELS offline."
    )
    parser.add_argument("source", type=Path, help="proof bundle directory or wallet JSON")
    parser.add_argument("--address", required=True)
    parser.add_argument("--block", required=True, type=int)
    parser.add_argument("--expect-hash", required=True)
    parser.add_argument("--evm", type=Path, help="ethereum-spec-evm in the EELS virtualenv")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = check_snapshot(
            args.source,
            args.address,
            args.block,
            args.expect_hash,
            engine_path(args.evm),
            args.out,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OverflowError,
        AttributeError,
    ) as exc:
        print(f"check-snapshot failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    if report["mismatched"]:
        return 1
    return 3 if report["unverified"] else 0


def rehearsal_command(argv):
    from .rehearsal import rehearse

    parser = argparse.ArgumentParser(
        prog="guixu rehearse-snapshot",
        description="Offline conditional migration using the accepted block 26667367 snapshot.",
    )
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--step1", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--assume-old-key-authorized", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        report = rehearse(
            args.bundle,
            args.step1,
            args.out,
            assume_old_key_authorized=args.assume_old_key_authorized,
        )
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OverflowError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"rehearse-snapshot failed: {exc}", file=sys.stderr)
        return 1
    print(report["status"], "· old key authorization ASSUMED · old signature UNVERIFIED")
    for name in ("migration", "small_probe", "native_probe"):
        step = report[name]
        print(name, step["status"], step.get("gas_status", ""), step.get("fee_wei", ""), "wei")
    print(args.out / "migration.json")
    print(args.out / "report.html")
    return 0 if report["rehearsal_passed"] else 1


def main():
    if sys.argv[1:2] == ["rehearse-snapshot"]:
        return rehearsal_command(sys.argv[2:])
    if sys.argv[1:2] == ["check-snapshot"]:
        return snapshot_command(sys.argv[2:])
    if sys.argv[1:2] == ["migrate-local"]:
        return migration_command(sys.argv[2:])
    if sys.argv[1:2] == ["fork"]:
        return fork_command(sys.argv[2:])
    if sys.argv[1:2] == ["portfolio"]:
        return portfolio_command(sys.argv[2:])
    if sys.argv[1:2] == ["restore"]:
        return restore_command(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "inspect", "compare", "clients"))
    parser.epilog = "See also restore, portfolio, fork, check-snapshot, rehearse-snapshot and migrate-local. Use --help on each."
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
