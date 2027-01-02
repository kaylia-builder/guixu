"""Replay the web read path offline. Times exclude network latency and user interaction.

From the project root, run .venv/bin/python scripts/profile_readonly.py --repeat 3.
Optionally pass --recording PATH (dRPC rpc-live.json or its containing directory).
The extended tape predates zero-balance stablecoin trials. Keep its original scope
for both sides of a comparison, never fall back to a live RPC or invent a response.
"""

import argparse
import hashlib
import io
import json
import re
import socket
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from guixu import fork_plan, inventory, mainnet, runtime, samples, web

CORE = 26679768
EXTENDED = 26679896
HEADS = {
    CORE: samples.BLOCKS[CORE],
    EXTENDED: "0x3efff36f949fb7accfc263cefcfbc3db21c49440c3c73ecb86604141985c6271",
}


def public_reads():
    """Reconstruct the exact RPC keys from the public snapshots and call references."""
    fixture = json.loads((samples.ROOT / str(CORE) / "core.json").read_text())
    rows = fixture["snapshots"]
    owner = rows[0]["address"]
    head = rows[0]["header"]
    if fixture["provider"] != "dRPC" or head["hash"] != HEADS[CORE]:
        raise ValueError("unexpected public fixture")
    tag = {"blockHash": head["hash"], "requireCanonical": True}
    yield "eth_chainId", [], "0x1"
    yield "eth_getBlockByNumber", ["finalized", False], head
    for row in rows:
        if row["header"] != head or row["chainId"] != 1:
            raise ValueError("mixed public fixture")
        address = row["address"]
        yield "eth_getProof", [address, sorted(row["storage"]), tag], row["proof"]
        yield "eth_getCode", [address, tag], row["code"]
        yield "eth_getBalance", [address, tag], row["balance"]
        yield "eth_getTransactionCount", [address, tag], row["nonce"]
        for slot, value in row["storage"].items():
            yield "eth_getStorageAt", [address, hex(int(slot, 16)), tag], value
    for query, value in zip(fork_plan.default_plan(1, owner), fixture["refs"], strict=True):
        tx = {"from": owner, "to": query["to"], "data": query["data"], "gas": "0x1e8480"}
        yield "eth_call", [tx, tag], value


def key(method, params):
    return json.dumps([method, params], sort_keys=True)


def load(recording):
    if recording:
        path = recording / "rpc-live.json" if recording.is_dir() else recording
        records = json.loads(path.read_text())
    else:
        records = list(public_reads())
    answers = {}
    for method, params, result in records:
        if answers.setdefault(key(method, params), result) != result:
            raise ValueError("conflicting answers for the same read")
    head = answers[key("eth_getBlockByNumber", ["finalized", False])]
    number = int(head["number"], 16)
    mainnet.verify_header(head, HEADS[number])
    if answers[key("eth_chainId", [])] != "0x1" or records[2][0] != "eth_getProof":
        raise ValueError("unexpected network or initial request")
    owner = records[2][1][0]
    if number == CORE and owner != "0x" + "0" * 36 + "dead":
        raise ValueError("unexpected core account")
    return number, owner, answers


def run(number, owner, answers):
    def transport(request, *, timeout):
        message = json.loads(request.data)
        lookup = key(message["method"], message["params"])
        if request.full_url != web.PROVIDERS["drpc"][1] or lookup not in answers:
            # The application may treat ValueError/KeyError as an optional missing asset.
            raise AssertionError("unrecorded request or wrong provider")
        body = {"jsonrpc": "2.0", "id": message["id"], "result": answers[lookup]}
        return io.BytesIO(json.dumps(body).encode())

    select = inventory.select

    def archived_scope(*args, **kwargs):
        kwargs["trials"] = False
        return select(*args, **kwargs)

    saved = []
    extended = number == EXTENDED
    with ExitStack() as stack:
        stack.enter_context(patch.object(socket.socket, "connect", side_effect=AssertionError))
        stack.enter_context(patch.object(mainnet, "urlopen", transport))
        if extended:
            stack.enter_context(patch.object(inventory, "select", archived_scope))
        meter = stack.enter_context(runtime.Meter())
        status, data = web.read_account(
            owner, build=True, discover=extended, provider="drpc", save=saved.append
        )
        usage = meter.usage()
    if status != 200 or len(saved) != 1 or data["hash"] != HEADS[number]:
        raise AssertionError("read did not produce a verified snapshot")
    state = saved[0]
    scope = data["proofScope"]
    counts = (len(scope), sum(map(len, scope.values())), len(data["checks"]))
    if counts != ((12, 23, 8) if extended else (7, 12, 8)):
        raise AssertionError("proof or query scope changed")
    evidence = {
        "report": {
            k: data[k]
            for k in ("hash", "mainnetRoot", "localRoot", "proofScope", "inventory", "checks")
        },
        "frozen": {
            k: state[k]
            for k in ("header", "alloc", "root", "inventory", "queries", "labels", "values")
        },
    }
    profile = data.get("readProfile")
    if re.search(r"0x[\da-fA-F]{8,}|https?://|eth_\w+", json.dumps(profile)):
        raise AssertionError("unexpected identifying fields in timing data")
    if profile is not None:
        stages = profile["stages"]
        if sum(row["rpcCalls"] for row in stages.values()) != usage["rpcCalls"]:
            raise AssertionError("stage requests do not match the operation budget")
        if any(
            row["failed"] or row["rpcFailures"] or row["rpcRetries"] or row["rpcReverts"]
            for row in stages.values()
        ):
            raise AssertionError("unexpected failure, retry or revert in the fixed responses")
        if state["readProfile"] != profile:
            raise AssertionError("frozen timing data differs from the report")
    return {
        **usage,
        "accounts": counts[0],
        "slots": counts[1],
        "checks": counts[2],
        "evidenceSHA256": hashlib.sha256(
            json.dumps(evidence, sort_keys=True).encode()
        ).hexdigest(),
        "readProfile": profile,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recording", type=Path)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare evidence and request count against docs/readonly-benchmark.json",
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    number, owner, answers = load(args.recording)
    runs = [run(number, owner, answers) for _ in range(args.repeat)]
    if len({r["evidenceSHA256"] for r in runs}) != 1:
        raise AssertionError("evidence differs between repetitions")
    if args.check:
        path = Path(__file__).resolve().parents[1] / "docs" / "readonly-benchmark.json"
        case = "p14" if number == EXTENDED else "p13" if args.recording else "core"
        expected = json.loads(path.read_text())["cases"][case]
        for run_data in runs:
            if run_data["evidenceSHA256"] != expected["evidenceSHA256"]:
                raise AssertionError("verified evidence changed from the baseline")
            if run_data["rpcCalls"] > expected["profile-after"]["rpcCalls"]:
                raise AssertionError("request count increased")
            if run_data["incomplete"] or not run_data["readProfile"]:
                raise AssertionError("incomplete measurement")
    result = {
        "source": "offline-dRPC-recording" if args.recording else "offline-public-core",
        "block": number,
        "scope": "archived-extended-without-trials" if number == EXTENDED else "core",
        "runs": runs,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
