"""Proof-bundle validation and local contract replay, with no network access."""

import json
from pathlib import Path

import pytest

from guixu import portfolio
from guixu.mainnet import word

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "fixtures/mainnet/26667143"
PYTHON = ROOT / ".guixu/eels/.venv/bin/python"
BLOCK = "0x0c2b68792b431d3b072b344aca8f0b37577d9213cb42883eaab1f1ce2532d7ab"


def save(path, data):
    path.write_text(json.dumps(data))


@pytest.fixture
def bundle(tmp_path):
    wallet = portfolio.read(SAMPLES / "wallet.json")
    contract = portfolio.read(SAMPLES / "contract.json")
    (tmp_path / "contracts").mkdir()
    (tmp_path / "views").mkdir()
    save(tmp_path / "wallet.json", wallet)
    save(tmp_path / "contracts" / (contract["address"] + ".json"), contract)
    query = {"label": "WETH decimals", "to": contract["address"], "data": "0x313ce567"}
    save(tmp_path / "plan.json", [query])
    save(
        tmp_path / "views/0.json",
        dict(
            **query,
            caller=wallet["address"],
            blockHash=BLOCK,
            value=word("18"),
            expected_revert=False,
        ),
    )
    return tmp_path


@pytest.mark.parametrize("field", ["caller", "blockHash", "to", "data", "label"])
def test_reject_mixed_reference(bundle, field):
    path = bundle / "views/0.json"
    view = portfolio.read(path)
    view[field] = "0x" + "00" * 32
    save(path, view)
    with pytest.raises(ValueError):
        portfolio.load_bundle(bundle, BLOCK)


def test_validate_proofs_before_execution(bundle):
    path = next((bundle / "contracts").glob("*.json"))
    obj = portfolio.read(path)
    obj["code"] = "0x"
    save(path, obj)
    with pytest.raises(ValueError, match="code hash"):
        portfolio.load_bundle(bundle, BLOCK)


def test_reject_missing_reference(bundle):
    save(bundle / "plan.json", portfolio.read(bundle / "plan.json") * 2)
    with pytest.raises(ValueError, match="missing"):
        portfolio.load_bundle(bundle, BLOCK)


@pytest.mark.parametrize(
    ("revert", "error", "value", "status"),
    [
        (True, "Revert", "0x", "UNVERIFIED_REVERT"),
        (False, None, "0x", "UNVERIFIED_EMPTY"),
        (False, "Revert", "0x", "MISMATCH"),
        (True, None, "0x", "MISMATCH"),
        (True, "OutOfGasError", "0x", "MISMATCH"),
        (False, None, word("0"), "MATCH"),
    ],
)
def test_call_status(bundle, revert, error, value, status):
    view = portfolio.read(bundle / "views/0.json")
    view.update(value=value, expected_revert=revert)
    assert portfolio.compare_view(view, {"error": error, "value": value})["status"] == status


@pytest.mark.skipif(not PYTHON.is_file(), reason="run scripts/setup_eels.sh")
def test_independent_replay(bundle):
    report = portfolio.replay(bundle, BLOCK, PYTHON, bundle / "good")
    assert report["matched"] == 1
    assert report["checks"][0]["sandbox"]["value"] == word("18")
    with pytest.raises(ValueError, match="new output"):
        portfolio.replay(bundle, BLOCK, PYTHON, bundle / "good")
    path = bundle / "views/0.json"
    save(path, dict(portfolio.read(path), value=word("0")))
    report = portfolio.replay(bundle, BLOCK, PYTHON, bundle / "bad")
    assert report["mismatched"] == 1
    assert report["checks"][0]["sandbox"]["value"] == word("18")


@pytest.mark.skipif(not PYTHON.is_file(), reason="run scripts/setup_eels.sh")
def test_missing_storage_never_assumed_zero(bundle):
    path = next((bundle / "contracts").glob("*.json"))
    obj = portfolio.read(path)
    del obj["storage"][word("2")]
    proofs = obj["proof"]["storageProof"]
    obj["proof"]["storageProof"] = [p for p in proofs if word(p["key"]) != word("2")]
    save(path, obj)
    report = portfolio.replay(bundle, BLOCK, PYTHON, bundle / "partial")
    assert report["mismatched"] == 1
    assert "missing slot" in report["checks"][0]["sandbox"]["error"]


def test_dependency_worker_never_reuses_state_or_probe_mode(bundle, pinned_eels):
    payload, _ = portfolio.load_bundle(bundle, BLOCK)
    expected = portfolio.execute(payload, PYTHON)
    with portfolio.view_worker(PYTHON) as evaluate:
        assert evaluate(payload) == expected
        token = payload["queries"][0]["to"]
        sparse = {k: v for k, v in payload["alloc"].items() if k != token}
        missing = evaluate(dict(payload, alloc=sparse))
        assert missing[0]["missing"] == {"address": token}
        assert "writes" in evaluate(payload, probe=True)[0]
        assert evaluate(payload) == expected


def test_view_worker_timeout_reaps_stalled_process(monkeypatch, tmp_path):
    import sys

    script = tmp_path / "_bogota_views.py"
    script.write_text("import time; time.sleep(20)")
    monkeypatch.setattr(portfolio, "__file__", str(tmp_path / "portfolio.py"))
    with portfolio.view_worker(sys.executable, timeout=0.15) as evaluate:
        with pytest.raises(ValueError, match="timed out"):
            evaluate({"queries": []})
