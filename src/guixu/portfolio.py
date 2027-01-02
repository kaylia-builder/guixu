"""Replay explicit mainnet portfolio queries against a proof-backed local state."""

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from threading import Timer

from .balances import diagnose
from .mainnet import verified_alloc
from .protocol import qty, raw


def read(path):
    return json.loads(path.read_text())


def load_bundle(source, expected_hash):
    raw(expected_hash, 32)
    wallet = read(source / "wallet.json")
    alloc = verified_alloc(wallet, expected_hash)
    caller = next(iter(alloc))
    for path in sorted((source / "contracts").glob("*.json")):
        entry = verified_alloc(read(path), expected_hash)
        if path.stem not in entry or path.stem in alloc:
            raise ValueError("duplicate account or incorrect snapshot filename")
        alloc.update(entry)

    plan = read(source / "plan.json")
    if not isinstance(plan, list) or not plan:
        raise ValueError("expected a non-empty query list")
    views = source / "views"
    if {p.name for p in views.glob("*.json")} != {f"{i}.json" for i in range(len(plan))}:
        raise ValueError("missing or unexpected mainnet results")

    references = []
    queries = []
    for i, query in enumerate(plan):
        view = read(views / f"{i}.json")
        if any(query[k] != view[k] for k in ("label", "to", "data")):
            raise ValueError(f"query {i} differs from the plan")
        if raw(view["blockHash"], 32) != raw(expected_hash, 32) or view["caller"] != caller:
            raise ValueError(f"query {i} has a different block or caller")
        if not isinstance(view["expected_revert"], bool):
            raise ValueError("missing mainnet call status")
        raw(view["value"])
        raw(query["data"])
        target = "0x" + raw(query["to"], 20).hex()
        if target not in alloc or alloc[target]["code"] == "0x":
            raise ValueError(f"missing contract for query {i}")
        queries.append({"to": target, "data": query["data"]})
        references.append(view)
    # Never give the local EVM the reference results.
    return {
        "alloc": alloc,
        "header": wallet["header"],
        "caller": caller,
        "queries": queries,
    }, references


@contextmanager
def view_worker(python, *, timeout=120):
    """Reuse interpreter startup for one sequential dependency search only."""
    worker = Path(__file__).with_name("_bogota_views.py")
    with subprocess.Popen(
        [python, "-I", worker, "--stream"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as proc:

        def evaluate(payload, *, probe=False):
            expired = False

            def stop():
                nonlocal expired
                expired = True
                proc.kill()

            timer = Timer(timeout, stop)
            timer.start()
            try:
                proc.stdin.write(json.dumps([payload, probe]) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
            except BrokenPipeError:
                line = ""
            finally:
                timer.cancel()
                timer.join()
            if expired:
                raise ValueError("Bogota view replay timed out")
            if not line.endswith("\n"):
                raise ValueError("Bogota view worker stopped")
            results = json.loads(line)
            if not isinstance(results, list) or len(results) != len(payload["queries"]):
                raise ValueError("Bogota view count mismatch")
            return results

        try:
            yield evaluate
        finally:
            # Do not keep a process or any state across assets, tasks, or proof checks.
            proc.kill()


def execute(payload, python, *, probe=False):
    worker = Path(__file__).with_name("_bogota_views.py")
    try:
        proc = subprocess.run(
            [python, "-I", worker, *(["--probe"] if probe else [])],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Bogota view replay timed out") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Bogota worker failed: {exc.stderr[-500:]}") from exc
    return json.loads(proc.stdout)


def compare_view(view, result, code=None):
    status = "MISMATCH"
    if result["value"] is not None and raw(result["value"]) == raw(view["value"]):
        if view["expected_revert"] and result["error"] == "Revert":
            status = "UNVERIFIED_REVERT"
        elif not view["expected_revert"] and result["error"] is None:
            status = "MATCH" if raw(view["value"]) else "UNVERIFIED_EMPTY"
    row = {
        "label": view["label"],
        "to": view["to"],
        "data": view["data"],
        "mainnet": {"value": view["value"], "reverted": view["expected_revert"]},
        "sandbox": result,
        "status": status,
    }
    diagnose(row, code)
    return row


def replay(source, expected_hash, python, out):
    if out.exists():
        raise ValueError("choose a new output directory")
    payload, references = load_bundle(source, expected_hash)
    results = execute(payload, python)
    alloc = payload["alloc"]
    checks = [
        compare_view(v, r, alloc[v["to"].lower()]["code"])
        for v, r in zip(references, results, strict=True)
    ]
    matched = sum(row["status"] == "MATCH" for row in checks)
    failed = sum(row["status"] == "MISMATCH" for row in checks)
    report = {
        "chainId": 1,
        "block": qty(payload["header"]["number"]),
        "blockHash": expected_hash,
        "address": payload["caller"],
        "scope": "Only listed calls and proven storage slots, not a complete portfolio",
        "engine": "EELS Bogota",
        "accounts": len(alloc),
        "verified_slots": sum(len(ac["storage"]) for ac in alloc.values()),
        "matched": matched,
        "mismatched": failed,
        "unverified": len(checks) - matched - failed,
        "checks": checks,
    }
    out.mkdir(parents=True, mode=0o700)
    for name, data in [("alloc", alloc), ("report", report)]:
        (out / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
    return report
