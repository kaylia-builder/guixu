import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from guixu.cli import main
from guixu.protocol import Frame, FrameReceipt, Mode
from guixu.receipts import analyze

ORDINARY = Frame(Mode.SENDER, 0, None, 5000, 5000, 0, b"")
LINK = replace(ORDINARY, flags=4)
SUCCESS = FrameReceipt(1, 100, 0, [])
FAILURE = FrameReceipt(0, 100, 0, [])
SKIP = FrameReceipt(2, 0, 0, [])


def test_adjacent_batches_and_independent_reverts():
    frames = (LINK, LINK, ORDINARY, LINK, ORDINARY, ORDINARY, ORDINARY)
    results = analyze(frames, [SUCCESS, FAILURE, SKIP, SUCCESS, SUCCESS, FAILURE, SUCCESS])
    assert [o.batch_start for o in results] == [0, 0, 0, 3, 3, None, None]
    assert [o.failed_at for o in results] == [1, 1, 1, None, None, 5, None]
    assert [o.rollback_scope for o in results] == [
        "BATCH",
        "BATCH",
        "NOT_EXECUTED",
        "NONE",
        "NONE",
        "FRAME",
        "NONE",
    ]
    assert results[0].execution_status == "SUCCEEDED"


@pytest.mark.parametrize("failed", [0, 1, 2])
def test_failure_at_every_batch_position(failed):
    receipts = [SUCCESS] * failed + [FAILURE] + [SKIP] * (2 - failed)
    outcomes = analyze((LINK, LINK, ORDINARY), receipts)
    assert all(o.failed_at == failed for o in outcomes)
    assert all(o.rollback_scope == "BATCH" for o in outcomes[: failed + 1])
    assert all(o.rollback_scope == "NOT_EXECUTED" for o in outcomes[failed + 1 :])


@pytest.mark.parametrize(
    ("frames", "receipts"),
    [
        ((LINK,), [SUCCESS]),
        ((ORDINARY,), [SKIP]),
        ((ORDINARY,), []),
        ((LINK, ORDINARY), [FAILURE, SUCCESS]),
        ((LINK, ORDINARY), [SUCCESS, SKIP]),
        ((LINK, ORDINARY), [replace(SUCCESS, state=1), FAILURE]),
        ((LINK, ORDINARY), [replace(SUCCESS, logs=[b"log"]), FAILURE]),
        ((LINK, ORDINARY), [FAILURE, replace(SKIP, execution=1)]),
        ((LINK, replace(ORDINARY, mode=Mode.VERIFY)), [SUCCESS, SUCCESS]),
        ((LINK, replace(ORDINARY, flags=1)), [SUCCESS, SUCCESS]),
        ((replace(ORDINARY, mode=Mode.VERIFY),), [FAILURE]),
        ((replace(ORDINARY, mode=Mode.PROOF),), [FAILURE]),
    ],
)
def test_reject_inconsistent_receipts(frames, receipts):
    with pytest.raises(ValueError):
        analyze(frames, receipts)


def test_block_8510_receipt_report(monkeypatch, capsys):
    path = Path(__file__).resolve().parents[1] / "fixtures" / "8510"
    monkeypatch.setattr(sys, "argv", ["guixu", "verify", "--archive", str(path), "--json"])
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["receipt_summary"] == {
        "atomic_batches": 7,
        "rolled_back_batches": 3,
        "batch_rollback_indices": [5, 18, 32],
        "rpc_status_comparisons": 1,
        "rpc_status_difference_indices": [33],
    }
    rows = report["transactions"]
    assert rows[33]["business_outcome"] == "UNKNOWN"
    assert rows[5]["rpc_status_comparison"] == "UNAVAILABLE"
    for i in [5, 18, 32]:
        frames = rows[i]["frames"]
        assert [f["failed_at"] for f in frames] == [None, None, 3, 3, 3]
        assert [f["status"] for f in frames] == [1, 1, 1, 0, 2]
        assert frames[2]["execution"] == 3000
        assert frames[2]["rollback_scope"] == "BATCH"
