"""Check the local lifecycle and ensure failures cannot be reported as successes."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from guixu.migration import AMOUNT, run, validate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    if not (ROOT / ".guixu/eels/.venv/bin/ethereum-spec-evm").is_file():
        pytest.skip("run scripts/setup_eels.sh")
    path = tmp_path_factory.mktemp("migration") / "run"
    result = run(path)
    assert result["status"] == "PASS"
    saved = (path / "migration.json").read_text()
    assert json.loads(saved) == result
    for field in ("secretKey", "seed", "private_key", "secret_key"):
        assert field not in saved
    return result


def test_same_address_and_opposite_authorities(report):
    steps = {s["name"]: s for s in report["steps"]}
    assert steps["pq_transfer"]["after"]["receiver_wei"] == 2 * AMOUNT
    assert steps["atomic_rollback"]["after"]["self_check"] == 0
    assert steps["migrate"]["after"]["self_check"] == 1
    assert steps["rollback_pq"]["rejected"] and not steps["pq_transfer"]["rejected"]
    assert (
        not steps["rollback_old_frame"]["rejected"] and steps["migrated_old_frame"]["rejected"]
    )
    assert steps["migrated_clear"]["after"] == steps["migrated_clear"]["before"]


@pytest.mark.parametrize(
    ("name", "key", "value"),
    [
        ("migrate", "frames", ["0x1"] * 5 + ["0x0"]),
        ("migrated_old_transfer", "rejected", []),
        ("other_pq", "state_root", "0x" + "11" * 32),
        ("pq_transfer", "gas", 0),
        ("pq_transfer", "receiver_wei", AMOUNT),
        ("atomic_rollback", "pq_key_id", "0x1"),
        ("migrate", "self_check", 0),
        ("migrated_clear", "code", "0x"),
        ("rollback_clear", "transaction_hash", "0x" + "11" * 32),
    ],
)
def test_invalid_result_rejected(report, name, key, value):
    altered = deepcopy(report)
    step = next(s for s in altered["steps"] if s["name"] == name)
    target = step if key in step else step["after"]
    target[key] = value
    with pytest.raises(ValueError):
        validate(altered)


def test_preserve_existing_output(tmp_path):
    with pytest.raises(ValueError, match="new output"):
        run(tmp_path)
