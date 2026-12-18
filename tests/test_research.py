import hashlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import rlp

from guixu.archive import SAMPLE, verify
from guixu.cli import main
from guixu.gas import data_cost, entry_only_transfer, settle
from guixu.protocol import LEAN, SECP, Transaction, digest, raw

ARCHIVE = Path(__file__).resolve().parents[1] / "fixtures" / "8510"


@pytest.fixture(scope="module")
def snapshot():
    return verify(ARCHIVE)


def test_block_commitments_and_settlement(snapshot):
    _, rows = snapshot
    assert len(rows) == 34
    assert sum(tx.frames[0].target == LEAN for tx, *_ in rows) == 15
    assert sum(tx.frames[0].target == SECP for tx, *_ in rows) == 19
    assert [i for i, row in enumerate(rows) if row[4]] == [8, 11, 21]
    for tx, _, gas, observed, _ in rows:
        assert gas.total == observed
        assert gas.verdict(observed) == "PASS"
        assert gas.verdict(observed + 1) == "FAIL"
        assert rlp.encode(rlp.decode(tx.encode()[1:])) == tx.encode()[1:]


def test_001(snapshot):
    data, rows = snapshot
    tx, receipts, gas, observed, _ = rows[33]
    assert tx.tx_hash == raw(SAMPLE)
    assert (
        tx.signature_hash.hex()
        == "8644bbdd5d653d407e1ac57f8bea6d03e3c47517fde91a7ca618f9333b2e7093"
    )
    assert (
        tx.witness_hash.hex()
        == "018bd99efa9f9e72ff79e6733aade76f1d4f05eb34346204bc363ab131d4b9eb"
    )
    assert tx.tx_hash != digest(tx.encode())
    assert [f.size for f in tx.frames] == [5781, 11, 39]
    assert len(tx.frames[0].data) == 5746
    assert [r.status for r in receipts] == [1, 1, 1]
    assert data["receipt"]["status"] == "0x0"
    assert data["receipts"][33]["status"] == "0x1"
    assert (gas.data_cost, gas.transfer_cost, gas.intrinsic) == (91552, 6000, 110977)
    assert (gas.content_bytes, gas.frame_execution, gas.state) == (5831, 29593, 0)
    assert gas.before_refund == 140570
    assert observed == gas.total == gas.floor == 385184


def test_atomic_batch_skips(snapshot):
    _, rows = snapshot
    tx, frames, *_ = rows[5]
    assert [f.flags for f in tx.frames[-3:]] == [4, 4, 0]
    assert [f.status for f in frames[-3:]] == [1, 0, 2]
    assert frames[-1].execution == 0


def test_proof_bytes_only_affect_witness(snapshot):
    tx = snapshot[1][33][0]
    f = tx.frames[0]
    modified = replace(f, data=f.data[:-1] + bytes([f.data[-1] ^ 1]))
    other = replace(tx, frames=(modified, *tx.frames[1:]))
    assert tx.signature_hash == other.signature_hash
    assert tx.witness_hash != other.witness_hash
    assert tx.tx_hash != other.tx_hash
    assert data_cost(f) == data_cost(replace(f, data=f.data[:64] + bytes(len(f.data) - 64)))


def test_empty_target_and_zero_address_are_distinct(snapshot):
    f = snapshot[1][33][0].frames[1]
    assert f.target is None
    assert replace(f, target=bytes(20)).size == f.size + 20


@pytest.mark.parametrize("value", ["0x1", "0xgg", "0x00 01", "", None])
def test_raw_rejects_invalid_data(value):
    with pytest.raises(ValueError):
        raw(value)


def test_unproven_refund_is_an_interval(snapshot):
    data, rows = snapshot
    tx, frames, _, observed, _ = rows[8]
    assert entry_only_transfer(tx, frames, raw(data["block"]["miner"]))
    assert not entry_only_transfer(tx, frames, tx.frames[2].target)
    gas = settle(tx, frames)
    assert gas.total is None
    assert gas.verdict(observed) == "INCONCLUSIVE"
    assert gas.minimum == 25312
    assert settle(tx, frames, refund_counter=0).total == 27161
    assert settle(tx, frames, refund_counter=100).total == 27061
    assert settle(tx, frames, refund_counter=999999).total == gas.minimum


def test_state_is_charged_above_floor(snapshot):
    tx, frames, gas, *_ = snapshot[1][33]
    extra_state = [*frames[:2], replace(frames[2], state=1500)]
    assert settle(tx, extra_state).total == gas.floor + 1500


def test_bad_frame_meter_or_count(snapshot):
    tx, frames, *_ = snapshot[1][33]
    with pytest.raises(ValueError, match="proof receipt"):
        settle(tx, [replace(frames[0], execution=21200), *frames[1:]])
    with pytest.raises(ValueError):
        settle(tx, frames[:-1])


def test_conflicting_aliases(snapshot):
    obj = snapshot[0]["transaction"]
    with pytest.raises(ValueError, match="conflicting"):
        Transaction.parse({**obj, "maxFee": "0x1"})


def test_wrong_profile_or_key(snapshot):
    obj = snapshot[0]["transaction"]
    with pytest.raises(ValueError):
        Transaction.parse({**obj, "chainId": "0x1"})
    first = obj["frames"][0]
    bad = {**first, "data": "0x00" + first["data"][4:]}
    with pytest.raises(ValueError, match="public key"):
        Transaction.parse({**obj, "frames": [bad, *obj["frames"][1:]]})


def test_reject_modified_receipt_even_if_checksums_updated(tmp_path):
    folder = tmp_path / "archive"
    shutil.copytree(ARCHIVE, folder)
    path = folder / "receipts.json"
    doc = json.loads(path.read_bytes())
    doc["result"][0]["frameReceipts"][-1]["status"] = "0x0"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="checksum"):
        verify(folder)
    manifest = folder / "manifest.json"
    obj = json.loads(manifest.read_bytes())
    obj["files"][path.name]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="receipt root"):
        verify(folder)


def test_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["guixu", "inspect", "--archive", str(ARCHIVE), "--json"])
    assert main() == 0
    row = json.loads(capsys.readouterr().out)
    assert row["hash"] == SAMPLE and row["computed_gas"] == 385184
    assert row["frames"][0]["input_bytes"] == 5746
