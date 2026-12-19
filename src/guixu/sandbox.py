"""Import one proven account into an empty Bogota state test, with no transactions."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import rlp
from trie import HexaryTrie

from .mainnet import verified_alloc, word
from .protocol import digest, qty, raw


def engine_path(explicit=None):
    engine = explicit or os.getenv("GUIXU_EVM")
    if not engine:
        local = Path(".guixu/eels/.venv/bin/ethereum-spec-evm")
        engine = local if local.is_file() else shutil.which("ethereum-spec-evm")
    if not engine or not os.access(engine, os.X_OK) or not Path(engine).is_file():
        raise ValueError("missing ethereum-spec-evm, run scripts/setup_eels.sh or set --evm")
    return Path(engine).resolve()


def import_alloc(executable, header, alloc):
    # --state-test suppresses system calls, rewards and block processing. No
    # user transaction runs. Environment fields only initialize the engine.
    env = {
        "currentCoinbase": header["miner"],
        "currentGasLimit": header["gasLimit"],
        "currentNumber": header["number"],
        "currentTimestamp": header["timestamp"],
        "currentRandom": header["mixHash"],
        "currentBaseFee": header["baseFeePerGas"],
        "currentExcessBlobGas": header["excessBlobGas"],
        "blockHashes": {},
        "withdrawals": [],
        "slotNumber": "0x0",
    }
    args = [
        str(executable),
        "t8n",
        "--state.fork",
        "Bogota",
        "--state.chainid",
        "1",
        "--state-test",
        "--input.alloc",
        "stdin",
        "--input.env",
        "stdin",
        "--input.txs",
        "stdin",
        "--output.alloc",
        "stdout",
        "--output.result",
        "stdout",
    ]
    try:
        run = subprocess.run(
            args,
            text=True,
            capture_output=True,
            timeout=60,
            input=json.dumps({"env": env, "alloc": alloc, "txs": []}),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Bogota sandbox timed out") from exc
    if run.returncode:
        raise ValueError(f"Bogota sandbox failed: {run.stderr.strip()[-300:]}")
    return json.loads(run.stdout)


def local_roots(address, account):
    """Compute the isolated one-account trie, never equate it to mainnet."""
    slots = HexaryTrie({})
    for key, value in account["storage"].items():
        number = int(value, 16)
        if number:
            slots[digest(raw(key, 32))] = rlp.encode(number)
    state = HexaryTrie({})
    state[digest(raw(address, 20))] = rlp.encode(
        [
            qty(account["nonce"]),
            qty(account["balance"]),
            slots.root_hash,
            digest(raw(account["code"])),
        ]
    )
    return slots.root_hash, state.root_hash


def compare_import(snapshot, alloc, output):
    (address,) = alloc
    expected = alloc[address]
    result = output["result"]
    if result["receipts"] or result["rejected"] or qty(result["gasUsed"]):
        raise ValueError("unexpected transaction activity")
    if set(output["alloc"]) != {address}:
        raise ValueError("sandbox account set mismatch")
    actual = output["alloc"][address]
    for field in ("balance", "nonce"):
        # EELS emits even-length hex rather than JSON-RPC quantities.
        if int(actual[field], 16) != qty(expected[field]):
            raise ValueError(f"sandbox {field} mismatch")
    code = raw(expected["code"])
    if raw(actual["code"]) != code:
        raise ValueError("sandbox bytecode mismatch")
    slots = {word(k): int(v, 16) for k, v in actual["storage"].items()}
    if any(k not in expected["storage"] for k in slots) or any(
        slots.get(k, 0) != int(v, 16) for k, v in expected["storage"].items()
    ):
        raise ValueError("sandbox storage mismatch")
    storage_root, local_root = local_roots(address, expected)
    if raw(result["stateRoot"], 32) != local_root:
        raise ValueError("sandbox local state root mismatch")
    header = snapshot["header"]
    delegated = len(code) == 23 and code.startswith(bytes.fromhex("ef0100"))
    complete = storage_root == raw(snapshot["proof"]["storageHash"], 32)
    return {
        "status": "MATCH" if complete else "PARTIAL_MATCH",
        "scope": "one account only, no external dependencies or transaction execution",
        "chain_id": 1,
        "block": qty(header["number"]),
        "block_hash": header["hash"],
        "mainnet_state_root": header["stateRoot"],
        "address": address,
        "balance_wei": str(qty(expected["balance"])),
        "nonce": qty(expected["nonce"]),
        "code_bytes": len(code),
        "code_hash": snapshot["proof"]["codeHash"],
        "delegate_not_loaded": "0x" + code[3:].hex() if delegated else None,
        "verified_slots": list(expected["storage"]),
        "storage_complete": complete,
        "mainnet_storage_root": snapshot["proof"]["storageHash"],
        "local_storage_root": "0x" + storage_root.hex(),
        "fork": "Bogota",
        "local_state_root": result["stateRoot"],
    }


def restore(snapshot, executable, output_dir, expected_hash=None):
    if output_dir.exists():
        raise ValueError("choose a new output directory")
    alloc = verified_alloc(snapshot, expected_hash)
    output = import_alloc(executable, snapshot["header"], alloc)
    report = compare_import(snapshot, alloc, output)
    report["expected_hash_checked"] = expected_hash is not None
    output_dir.mkdir(mode=0o700, parents=True)
    for name, obj in (
        ("snapshot", snapshot),
        ("alloc", alloc),
        ("sandbox", output),
        ("report", report),
    ):
        with (output_dir / f"{name}.json").open("x") as f:
            json.dump(obj, f, indent=2)
            f.write("\n")
    return report
