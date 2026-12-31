"""Check the local lifecycle and ensure failures cannot be reported as successes."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier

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


def test_cancelling_one_rehearsal_leaves_the_other_running(pinned_eels, tmp_path):
    ready = Barrier(2, timeout=30)
    out = tmp_path / "cancelled"

    def rehearse(cancel):
        def progress(step, address):
            if step == "delegate":
                ready.wait()
                if cancel:
                    raise InterruptedError

        return run(out if cancel else None, progress=progress)

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancelled = pool.submit(rehearse, True)
        other = pool.submit(rehearse, False)
        with pytest.raises(InterruptedError):
            cancelled.result()
        assert other.result()["status"] == "PASS"
    assert not out.exists()


def test_cli_can_run_without_a_directory_and_print_the_report(tmp_path, monkeypatch, capsys):
    from guixu import cli

    if not (ROOT / ".guixu/eels/.venv/bin/ethereum-spec-evm").is_file():
        pytest.skip("run scripts/setup_eels.sh")
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".guixu").mkdir()
    (tmp_path / ".guixu/eels").symlink_to(ROOT / ".guixu/eels")
    trace = tmp_path / "trace-existing.jsonl"
    trace.write_text("keep")
    assert cli.migration_command([]) == 0
    assert trace.read_text() == "keep"
    output = capsys.readouterr().out
    [page] = (tmp_path / ".guixu/reports").glob("*/report.html")
    assert str(page.relative_to(tmp_path)) in output
    data = json.loads(page.with_name("migration.json").read_text())
    steps = {s["name"]: s for s in data["steps"]}
    html = page.read_text()
    assert data["address"] in html and data["recipient"] in html
    assert "0.01" in html and "leanSPHINCS" in html and "回滚" in html
    assert 'href="migration.json"' in html
    assert steps["pq_transfer"]["transaction_hash"] in html
    # Exclude all independent authorization and rollback probes.
    total_fee = 10**19 - 2 * AMOUNT - steps["pq_transfer"]["after"]["balance_wei"]
    assert f"{total_fee:,} wei" in html
    for field in ("secretKey", "seed", "private_key", "secret_key", "<script"):
        assert field not in html


def test_launcher_does_not_open_an_old_report_on_failure(tmp_path):
    import subprocess

    launcher = ROOT / "归墟测试预演.command"
    assert launcher.is_file()
    # A clean checkout must give setup guidance, without running a browser.
    script = tmp_path / launcher.name
    script.write_bytes(launcher.read_bytes())
    result = subprocess.run(["/bin/sh", script], cwd=tmp_path.parent, capture_output=True)
    assert result.returncode != 0
    assert b"setup_eels.sh" in result.stderr
    assert not (tmp_path / ".guixu").exists()


def test_cost_calibration_tracks_the_checked_eels_wallet(report):
    from guixu import costs

    steps = {s["name"]: s for s in report["steps"]}
    assert report["revision"] == costs.REFERENCE_REVISION
    assert report["chain"] == 31337
    for key, name in costs.REFERENCE_STEPS.items():
        row = steps[name]
        assert costs.REFERENCE_GAS[key] == row["gas"]
        assert row["receipts"] == 1
        assert row["sponsor_after"] == row["sponsor_before"]
