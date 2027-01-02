"""Read-only, block-pinned Anvil forks and on-demand Bogota state loading."""

import json
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context

from .balances import is_balance_call
from .fork_plan import default_plan
from .mainnet import HEADER, CallReverted, rpc, verified_alloc, verify_header
from .portfolio import compare_view, read, replay, view_worker
from .protocol import qty, raw


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def parallel(fn, items):
    with ThreadPoolExecutor(3) as pool:
        # Each thread gets its own context, sharing only the current job's meter.
        futures = [pool.submit(copy_context().run, fn, item) for item in items]
        return [future.result() for future in futures]


def check_head(url, chain, header, tag):
    if qty(rpc(url, "eth_chainId")) != chain:
        raise ValueError("wrong chain ID")
    block = rpc(url, "eth_getBlockByNumber", tag, False)
    if (block["number"], block["hash"], block["stateRoot"]) != (
        header["number"],
        header["hash"],
        header["stateRoot"],
    ):
        raise ValueError("chain head differs from pinned block")


@contextmanager
def anvil(url, chain, header):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    local = f"http://127.0.0.1:{port}"
    command = [
        "anvil",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--quiet",
        "--accounts",
        "0",
        "--no-cors",
        "--no-mining",
        "--no-storage-caching",
        "--network",
        "ethereum",
        "--fork-url",
        url,
        "--fork-block-number",
        str(qty(header["number"])),
    ]
    # Standard EVM getters only. Nitro headers lack the Cancun blob gas field.
    # Avoid OP fee simulation, which can reject calls from an unfunded address.
    if chain == 42161 and header.get("excessBlobGas") is None:
        command.extend(["--hardfork", "shanghai"])
    proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if proc.poll() is not None:
                raise ValueError("Anvil could not start with the requested network and block")
            try:
                rpc(local, "eth_chainId")
                break
            except ValueError:
                time.sleep(0.2)
        else:
            raise ValueError("Anvil startup timed out")
        check_head(local, chain, header, "latest")
        yield local
        check_head(local, chain, header, "latest")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def account(url, address, tag):
    code = rpc(url, "eth_getCode", address, tag)
    raw(code)
    return {
        "balance": hex(qty(rpc(url, "eth_getBalance", address, tag))),
        "nonce": hex(qty(rpc(url, "eth_getTransactionCount", address, tag))),
        "code": code.lower(),
        "storage": {},
    }


def call(url, caller, query, tag):
    tx = {"from": caller, "to": query["to"], "data": query["data"], "gas": "0x1e8480"}
    try:
        value = rpc(url, "eth_call", tx, tag)
        raw(value)
        return {"value": value, "error": None}
    except CallReverted as exc:
        return {"value": exc.data, "error": "Revert"}


def delegation(url, local, code, tag):
    """Check the EIP-7702 pointer and its code separately from wallet storage."""
    if not code.startswith("0xef0100") or len(raw(code)) != 23:
        return None
    target = "0x" + code[8:]
    remote = raw(rpc(url, "eth_getCode", target, tag))
    if remote != raw(rpc(local, "eth_getCode", target, "latest")):
        raise ValueError("delegate code differs between RPC and fork")
    return {
        "target": target,
        "code": "0x" + remote.hex(),
        "code_bytes": len(remote),
        "behavior_verified": False,
    }


def hydrate(local, payload, python, *, tag="latest"):
    """Run until no dependency is missing. Each pass restarts all calls from scratch."""
    with view_worker(python) as evaluate:
        return _hydrate(local, payload, tag, evaluate)


def _hydrate(local, payload, tag, evaluate):
    alloc = payload["alloc"]
    for turn in range(32):
        results = evaluate(payload)
        missing = sorted(
            {
                (r["missing"]["address"], r["missing"].get("slot", ""))
                for r in results
                if "missing" in r
            }
        )
        if not missing:
            if any(r["error"] not in (None, "Revert") for r in results):
                raise ValueError("unsupported Bogota view or unexpected write")
            return turn

        def fetch(pair):
            address, slot = pair
            raw(address, 20)
            if not slot:
                if address in alloc:
                    raise ValueError("repeated account request")
                return account(local, address, tag)
            raw(slot, 32)
            if address not in alloc or slot in alloc[address]["storage"]:
                raise ValueError("invalid slot request")
            val = rpc(local, "eth_getStorageAt", address, hex(int(slot, 16)), tag)
            raw(val, 32)
            return val

        values = parallel(fetch, missing)
        for (address, slot), value in zip(missing, values, strict=True):
            if slot:
                alloc[address]["storage"][slot] = value
            else:
                alloc[address] = value
    raise ValueError("incomplete fork state after 32 passes")


def prove(url, header, address, row, *, proof_reader=None):
    block = {"blockHash": header["hash"], "requireCanonical": True}
    proof = (proof_reader or rpc)(url, "eth_getProof", address, sorted(row["storage"]), block)
    snap = dict(row, chainId=1, address=address, proof=proof, header=header)
    if verified_alloc(snap, header["hash"]) != {address: row}:
        raise ValueError("fork account differs from proof")
    return snap


def bogota(local, proof_url, address, header, plan, wallet, views, python, out):
    alloc = {address: wallet}
    payload = {
        "caller": address,
        "header": header,
        "alloc": alloc,
        "queries": [{"to": q["to"], "data": q["data"]} for q in plan],
    }
    passes = hydrate(local, payload, python)
    bundle = out / "bundle"
    (bundle / "contracts").mkdir(parents=True)
    (bundle / "views").mkdir()
    save(bundle / "plan.json", plan)
    for i, view in enumerate(views):
        save(bundle / "views" / f"{i}.json", view)

    def verify(addr):
        snap = prove(proof_url, header, addr, alloc[addr])
        path = (
            bundle / "wallet.json" if addr == address else bundle / "contracts" / f"{addr}.json"
        )
        save(path, snap)

    parallel(verify, alloc)
    # The final run reads only the proof-verified saved bundle, without Anvil or RPC.
    verified = replay(bundle, header["hash"], python, out / "sandbox")
    return verified, passes


def run_fork(url, chain, address, plan_path, block, expected, python, out, proof_url=None):
    raw(address, 20)
    address = address.lower()
    raw(expected, 32)
    if out.exists():
        raise ValueError("choose a new output directory")
    plan = read(plan_path) if plan_path else default_plan(chain, address)
    if not isinstance(plan, list) or not plan:
        raise ValueError("expected non-empty call list")
    for q in plan:
        raw(q["to"], 20)
        raw(q["data"])
        if not isinstance(q["label"], str):
            raise ValueError("expected a call label")
    tag = hex(block)
    head = rpc(url, "eth_getBlockByNumber", tag, False)
    if head["number"] != tag or raw(head["hash"], 32) != raw(expected, 32):
        raise ValueError("unexpected remote block")
    check_head(url, chain, head, tag)
    if chain == 1:
        head = {k: head[k] for k in [*HEADER, "hash"]}
        verify_header(head, expected)
        check_head(proof_url or url, chain, head, tag)
    out.mkdir(parents=True, mode=0o700)
    with anvil(url, chain, head) as local:
        reference = account(url, address, tag)
        wallet = account(local, address, "latest")
        if reference != wallet:
            raise ValueError("account differs between RPC and fork")

        def compare(q):
            upstream = call(url, address, q, tag)
            forked = call(local, address, q, "latest")
            view = dict(
                q,
                caller=address,
                blockHash=head["hash"],
                value=upstream["value"],
                expected_revert=upstream["error"] == "Revert",
            )
            return view, forked

        pairs = parallel(compare, plan)
        views = [v for v, _ in pairs]
        checks = []
        for view, forked in pairs:
            code = None
            if (
                chain != 1
                and view["expected_revert"]
                and view["value"] == "0x"
                and is_balance_call(view["data"])
                and forked == {"error": "Revert", "value": "0x"}
            ):
                code = rpc(url, "eth_getCode", view["to"], tag)
                if raw(code) != raw(rpc(local, "eth_getCode", view["to"], "latest")):
                    raise ValueError("balance contract differs between RPC and fork")
            row = compare_view(view, forked, code)
            row["rpc"] = row.pop("mainnet")
            row["anvil"] = row.pop("sandbox")
            checks.append(row)
        report = {
            "chainId": chain,
            "block": block,
            "blockHash": expected,
            "stateRoot": head["stateRoot"],
            "address": address,
            "rpc_account": reference,
            "fork_account": wallet,
            "delegation": delegation(url, local, reference["code"], tag),
            "scope": "Only the listed reads. No cross-chain messaging or migration.",
            "execution": "Anvil EVM (Shanghai)"
            if chain == 42161 and head.get("excessBlobGas") is None
            else "Anvil EVM (default)",
            "checks": checks,
            "bogota": False,
            "verified_proofs": False,
        }
        if chain == 1:
            verified, passes = bogota(
                local, proof_url or url, address, head, plan, wallet, views, python, out
            )
            report.update(
                bogota=True,
                verified_proofs=True,
                fetch_passes=passes,
                accounts=verified["accounts"],
                slots=verified["verified_slots"],
            )
            for row, result in zip(checks, verified["checks"], strict=True):
                row["bogota"] = result["sandbox"]
                if row["status"] != result["status"]:
                    row["status"] = "MISMATCH"
                    row.pop("balance_check", None)
                elif "balance_check" in result:
                    row["balance_check"] = result["balance_check"]
        check_head(url, chain, head, tag)
    report["matched"] = sum(r["status"] == "MATCH" for r in checks)
    report["mismatched"] = sum(r["status"] == "MISMATCH" for r in checks)
    report["unverified"] = len(checks) - report["matched"] - report["mismatched"]
    save(out / "fork.json", report)
    return report
