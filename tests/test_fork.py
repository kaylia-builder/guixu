"""Offline tests. Anvil and live RPCs are deliberately not required."""

import json
from contextlib import nullcontext
from pathlib import Path

import pytest

from guixu import fork
from guixu.fork_plan import default_plan
from guixu.mainnet import CallReverted, word

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "fixtures/mainnet/26667143"
PYTHON = ROOT / ".guixu/eels/.venv/bin/python"
A = "0x" + "ab" * 20
HASH = "0x" + "34" * 32
HEAD = {"number": "0x13", "hash": HASH, "stateRoot": "0x" + "22" * 32}


@pytest.mark.parametrize("chain,count", [(1, 8), (10, 8), (8453, 8), (42161, 9)])
def test_plan(chain, count):
    plan = default_plan(chain, A)
    assert len({(q["to"], q["data"]) for q in plan}) == count
    assert all(len(q["to"]) == 42 for q in plan)
    assert next(q["data"] for q in plan if q["label"] == "USDC") == "0x70a08231" + A[2:].zfill(
        64
    )


def test_delegate_target(monkeypatch):
    monkeypatch.setattr(fork, "rpc", lambda *args: "0x6000")
    assert fork.delegation("rpc", "fork", "0x", "0x13") is None
    marker = "0xef0100" + A[2:]
    d = fork.delegation("rpc", "fork", marker, "0x13")
    assert d["target"] == A and not d["behavior_verified"] and d["code_bytes"] == 2
    monkeypatch.setattr(fork, "rpc", lambda url, *args: "0x" if url == "rpc" else "0xab")
    with pytest.raises(ValueError, match="delegate code"):
        fork.delegation("rpc", "fork", marker, "0x13")


@pytest.mark.parametrize("issue", ["wrong_chain", "wrong_hash", "wrong_root"])
def test_head_pin(monkeypatch, issue):
    def rpc(url, method, *params):
        if method == "eth_chainId":
            return "0xa" if issue == "wrong_chain" else "0x1"
        return dict(HEAD, **{("hash" if issue == "wrong_hash" else "stateRoot"): "0x00"})

    monkeypatch.setattr(fork, "rpc", rpc)
    with pytest.raises(ValueError):
        fork.check_head("fork", 1, HEAD, "latest")


@pytest.mark.parametrize(
    "scenario", ["ok", "revert", "wrong_value", "missing", "changed_account"]
)
def test_l2_calls(monkeypatch, tmp_path, scenario):
    def rpc(url, method, *params):
        if method == "eth_chainId":
            return "0xa"
        if method == "eth_getBlockByNumber":
            return HEAD
        assert params[-1] == ("latest" if url == "local" else "0x13")
        if method == "eth_getBalance":
            return "0x1" if scenario == "changed_account" and url == "local" else "0x0"
        if method == "eth_getTransactionCount":
            return "0x0"
        if method == "eth_getCode":
            return "0x"
        assert method == "eth_call" and params[0]["from"] == A
        if scenario == "missing":
            raise ValueError("RPC missing")
        if scenario == "revert":
            raise CallReverted("0x")
        return word("12" if url == "local" and scenario == "wrong_value" else "0")

    monkeypatch.setattr(fork, "rpc", rpc)
    monkeypatch.setattr(fork, "anvil", lambda *args: nullcontext("local"))
    dest = tmp_path / "run"

    def run():
        return fork.run_fork("upstream", 10, A, None, 19, HASH, None, dest)

    if scenario in ("missing", "changed_account"):
        with pytest.raises(ValueError):
            run()
        assert not (dest / "fork.json").exists()
        return
    report = run()
    assert report == json.loads((dest / "fork.json").read_text())
    assert not report["verified_proofs"] and not report["bogota"]
    assert report["matched"] == (8 if scenario == "ok" else 0)
    assert report["unverified"] == (8 if scenario == "revert" else 0)
    assert report["mismatched"] == (8 if scenario == "wrong_value" else 0)


@pytest.mark.skipif(not PYTHON.is_file(), reason="run scripts/setup_eels.sh")
def test_fetch_from_empty_contract_set_then_verify(monkeypatch, tmp_path):
    wallet = fork.read(SAMPLE / "wallet.json")
    contract = fork.read(SAMPLE / "contract.json")
    caller = wallet["address"]
    target = contract["address"]
    head = wallet["header"]

    def rpc(url, method, addr, *params):
        obj = contract if addr == target else wallet
        if method == "eth_getProof":
            assert url == "proof" and params[1]["blockHash"] == head["hash"]
            proof = obj["proof"].copy()
            proof["storageProof"] = [
                v for v in proof["storageProof"] if word(v["key"]) in params[0]
            ]
            return proof
        assert url == "local" and params[-1] == "latest"
        if method == "eth_getStorageAt":
            return obj["storage"][word(params[0])]
        return obj[
            {
                "eth_getBalance": "balance",
                "eth_getTransactionCount": "nonce",
                "eth_getCode": "code",
            }[method]
        ]

    monkeypatch.setattr(fork, "rpc", rpc)
    plan = [{"to": target, "data": "0x313ce567", "label": "WETH decimals"}]
    views = [
        dict(
            plan[0],
            caller=caller,
            blockHash=head["hash"],
            value=word("18"),
            expected_revert=False,
        )
    ]
    report, passes = fork.bogota(
        "local",
        "proof",
        caller,
        head,
        plan,
        fork.account("local", caller, "latest"),
        views,
        PYTHON,
        tmp_path,
    )
    assert passes == 2 and report["matched"] == 1
    assert report["accounts"] == 2 and report["verified_slots"] == 1
    broken = fork.read(tmp_path / "sandbox/alloc.json")[target]
    broken["storage"][word("2")] = word("0")
    with pytest.raises(ValueError, match="storage value"):
        fork.prove("proof", head, target, broken)
