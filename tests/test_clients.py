import json
import shutil
import sys
from pathlib import Path

import pytest

from guixu.archive import load
from guixu.cli import main
from guixu.clients import client_report, identity
from guixu.protocol import Transaction

CLIENTS = Path(__file__).resolve().parents[1] / "fixtures" / "clients"


def test_all_client_pairs(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["guixu", "clients", "--archive", str(CLIENTS), "--json"])
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report["clients"]) == {"geth", "erigon", "nimbus"}
    for client in report["clients"].values():
        assert client["verified_transactions"] == 34
        assert client["rollback_indices"] == [5, 18, 32]
        assert client["single_transaction_matches_block_object"]
        assert client["single_receipt_matches_block_object"]
        assert client["single_status"] == "0x1"
        assert client["single_rpc_differences"] == []
    assert len(report["pairs"]) == 3
    for pair in report["pairs"]:
        assert pair["matching_receipts"] == 34
        assert not pair["rpc_differences"]
        assert not pair["single_rpc_differences"]
        assert ("target" in pair["frame_key_differences"]) == ("geth" in pair["clients"])
        assert ("nonceKeys" in pair["transaction_key_differences"]) == (
            "geth" in pair["clients"]
        )


def test_optional_target_is_not_zero_address():
    tx = load(CLIENTS / "geth")["transaction"]
    expected = Transaction.parse(tx)
    assert "nonceKeys" not in tx and "target" not in tx["frames"][1]
    tx["nonceKeys"] = []
    tx["frames"][1]["target"] = None
    assert Transaction.parse(tx) == expected
    tx["frames"][1]["target"] = "0x" + "00" * 20
    assert Transaction.parse(tx).tx_hash != expected.tx_hash
    with pytest.raises(ValueError, match="nonceKeys"):
        Transaction.parse({**tx, "nonceKeys": ["0x01"]})


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("cache", "HIT"),
        ("upstream_host", "another.example.com"),
        ("received_at", "2020-01-01T00:00:00Z"),
        ("request", {"method": "eth_chainId", "params": []}),
    ],
)
def test_wrong_provenance(tmp_path, field, bad_value):
    data = load(CLIENTS / "nimbus")
    manifest = json.loads((CLIENTS / "nimbus" / "manifest.json").read_bytes())
    manifest["files"]["receipt.json"][field] = bad_value
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        identity(tmp_path, data)


def test_client_version_change():
    data = load(CLIENTS / "nimbus")
    data["client-end"] = "Nimbus/changed"
    with pytest.raises(ValueError, match="client version"):
        identity(CLIENTS / "nimbus", data)


def test_duplicate_client_is_not_an_independent_pair(tmp_path):
    for folder in ("first", "second"):
        shutil.copytree(CLIENTS / "geth", tmp_path / folder)
    with pytest.raises(ValueError, match="duplicate client"):
        client_report(tmp_path)
