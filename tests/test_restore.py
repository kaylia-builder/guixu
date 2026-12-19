"""Offline proof checks and optional integration with the pinned Bogota engine."""

import json
import sys
from pathlib import Path

import pytest

from guixu import mainnet, sandbox
from guixu.cli import main

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "fixtures/mainnet/26667143"
BLOCK = "0x0c2b68792b431d3b072b344aca8f0b37577d9213cb42883eaab1f1ce2532d7ab"
EVM = ROOT / ".guixu/eels/.venv/bin/ethereum-spec-evm"


def read(name):
    return json.loads((ARCHIVE / f"{name}.json").read_text())


@pytest.mark.parametrize(
    ("name", "nonce", "code_size", "slots"),
    [
        ("wallet", 18915339, 0, 0),
        ("account", 5979, 23, 0),
        ("contract", 1, 3124, 4),
    ],
)
def test_proven_account(name, nonce, code_size, slots):
    s = read(name)
    account = mainnet.verified_alloc(s, BLOCK)[s["address"]]
    assert int(account["nonce"], 16) == nonce
    assert len(account["code"]) == code_size * 2 + 2
    assert len(account["storage"]) == slots
    storage, _ = sandbox.local_roots(s["address"], account)
    assert (storage.hex() == s["proof"]["storageHash"][2:]) == (name != "contract")


@pytest.mark.parametrize(
    "change",
    [
        "nonce",
        "code",
        "balance",
        "fake_balance",
        "chain",
        "state_root",
        "proof",
        "wrong_address",
        "missing_slot",
        "extra_slot",
        "storage",
        "storage_proof",
        "zero_slot",
    ],
)
def test_bad_snapshot_rejected_before_import(change):
    s = read("contract")
    p = s["proof"]
    if change in ("nonce", "balance", "code"):
        s[change] = "0x00" if change == "code" else "0x0"
    elif change == "fake_balance":
        s["balance"] = p["balance"] = "0x1"
    elif change == "chain":
        s["chainId"] = 705632405
    elif change == "state_root":
        s["header"]["stateRoot"] = "0x" + "00" * 32
    elif change == "proof":
        p["accountProof"].pop()
    elif change == "wrong_address":
        s["address"] = p["address"] = "0x" + "ff" * 20
    elif change == "missing_slot":
        p["storageProof"].pop()
    elif change == "extra_slot":
        p["storageProof"].append(p["storageProof"][0])
    elif change == "storage":
        s["storage"][mainnet.word("1")] = mainnet.word("2")
    elif change == "storage_proof":
        p["storageProof"][0]["proof"] = []
    elif change == "zero_slot":
        s["storage"][mainnet.word("999")] = mainnet.word("1")
        next(x for x in p["storageProof"] if int(x["key"], 16) == 999)["value"] = "0x1"
    with pytest.raises(ValueError):
        mainnet.verified_alloc(s, BLOCK)


def test_capture_pins_every_read(monkeypatch):
    s = read("contract")
    calls = []

    def fake(url, method, *params):
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBlockByNumber":
            assert params == ("finalized", False)
            return s["header"]
        calls.append(method)
        assert params[0] == s["address"]
        assert params[-1] == {"blockHash": BLOCK, "requireCanonical": True}
        if method == "eth_getStorageAt":
            return s["storage"][mainnet.word(params[1])]
        if method == "eth_getProof":
            assert params[1] == list(s["storage"])
        return {
            "eth_getProof": s["proof"],
            "eth_getBalance": s["balance"],
            "eth_getCode": s["code"],
            "eth_getTransactionCount": s["nonce"],
        }[method]

    monkeypatch.setattr(mainnet, "rpc", fake)
    result = mainnet.capture("unused", s["address"], "finalized", ["0", "1", "0x2", "999"])
    assert len(calls) == 8
    assert result == s


def test_wrong_network_and_wrong_anchor(monkeypatch):
    s = read("wallet")
    monkeypatch.setattr(mainnet, "rpc", lambda *_: "0xaa36a7")
    with pytest.raises(ValueError, match="mainnet"):
        mainnet.capture("unused", s["address"], "finalized", [])
    with pytest.raises(ValueError, match="expected hash"):
        mainnet.verified_alloc(s, "0x" + "00" * 32)


@pytest.mark.parametrize("field", ["balance", "nonce", "storage", "code", "root", "activity"])
def test_wrong_sandbox_data_cannot_pass(field, monkeypatch, tmp_path):
    s = read("contract")
    alloc = mainnet.verified_alloc(s)
    account = alloc[s["address"]]
    _, root = sandbox.local_roots(s["address"], account)
    result = {"stateRoot": "0x" + root.hex(), "gasUsed": "0x0", "receipts": [], "rejected": []}
    if field == "storage":
        account[field] = {}
    elif field == "root":
        result["stateRoot"] = s["header"]["stateRoot"]
    elif field == "activity":
        result["gasUsed"] = "0x1"
    else:
        account[field] = "0x00"
    monkeypatch.setattr(sandbox, "import_alloc", lambda *_: {"alloc": alloc, "result": result})
    out = tmp_path / "bad"
    with pytest.raises(ValueError, match="sandbox|activity"):
        sandbox.restore(s, "unused", out)
    assert not out.exists()


@pytest.mark.skipif(not EVM.is_file(), reason="install EELS with scripts/setup_eels.sh")
@pytest.mark.parametrize("name", ["wallet", "account", "contract"])
def test_offline_cli_with_real_eels(name, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mainnet, "rpc", lambda *_: pytest.fail("unexpected RPC"))
    dest = tmp_path / name
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "guixu",
            "restore",
            "--snapshot",
            str(ARCHIVE / f"{name}.json"),
            "--evm",
            str(EVM),
            "--out",
            str(dest),
            "--json",
            "--expect-hash",
            BLOCK,
        ],
    )
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report == json.loads((dest / "report.json").read_text())
    assert report["status"] == ("PARTIAL_MATCH" if name == "contract" else "MATCH")
    assert report["storage_complete"] == (name != "contract")
    assert bool(report["delegate_not_loaded"]) == (name == "account")
    assert report["block"] == 26667143
    assert report["mainnet_state_root"] != report["local_state_root"]
    assert json.loads((dest / "alloc.json").read_text()) == mainnet.verified_alloc(read(name))
    assert main() == 1
    assert "new output directory" in capsys.readouterr().err
