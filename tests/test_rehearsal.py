"""Only the accepted local block 26667367 bundle is used for execution."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from guixu import cli, portfolio, rehearsal

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / ".guixu/fork-1617/tokens/1/bundle"
STEP1 = ROOT / ".guixu/step1-26667367"
LOCAL = pytest.mark.skipif(
    not (BUNDLE / "wallet.json").is_file()
    or not (STEP1 / "report.json").is_file()
    or not (ROOT / ".guixu/eels/.venv/bin/ethereum-spec-evm").is_file(),
    reason="requires private Step 1 archive and pinned EELS",
)
BALANCE = 186248373884359
PRICE = 61463689


def argv(out):
    return ["guixu", "rehearse-snapshot", str(BUNDLE), "--step1", str(STEP1), "--out", str(out)]


def test_explicit_assumption_required(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", argv(tmp_path / "out"))
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "--assume-old-key-authorized" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@LOCAL
def test_real_pinned_migration_and_failed_native_probe(tmp_path, monkeypatch, capsys):
    dest = tmp_path / "run"
    original = (BUNDLE / "wallet.json").read_bytes()
    before = portfolio.read(STEP1 / "report.json")
    monkeypatch.setattr(sys, "argv", [*argv(dest), "--assume-old-key-authorized"])
    assert cli.main() == 0
    report = portfolio.read(dest / "migration.json")
    assert report["status"] == "CONDITIONAL_MIGRATION_SUCCEEDED"
    assert report["rehearsal_passed"] is True
    assert report["environment"] == "REAL_ACCOUNT_SIMULATION"
    assert report["old_key_authorization"] == "ASSUMED"
    assert report["old_signature"] == "UNVERIFIED"
    assert report["setup_gas"] == "NOT_SIMULATED"
    assert report["block"] == 26667367 and report["blockHash"] == before["blockHash"]
    assert report["address"] == before["address"]
    assert report["snapshot_root"] == before["local_state_root"]
    assert report["base_fee_per_gas_wei"] == PRICE
    assert report["uncovered_items"] == before["uncovered_items"]
    assert report["initial"]["balance_wei"] == BALANCE
    assert report["initial"]["nonce"] == 8 and report["initial"]["code"] == "0x"
    migrated = report["migration"]
    assert migrated["before"]["balance_wei"] == BALANCE and migrated["before"]["nonce"] == 8
    assert migrated["before"]["code"] == "0xef0100" + report["bootstrap"][2:]
    assert migrated["before"]["storage"] == {}
    assert migrated["status"] == "SUCCESS" and migrated["gas_status"] == "PAID"
    assert migrated["frames"] == ["0x1"] * 5
    assert migrated["after"]["code"] == "0xef0101" + report["wallet"][2:]
    assert int(migrated["after"]["storage"]["1"], 16) == int(report["pq_key_id"], 16) != 0
    assert migrated["after"]["storage"]["2"] == "0x1"
    assert migrated["after"]["nonce"] == 9
    post = portfolio.read(dest / "post-migration.json")
    assert int(post[report["address"]]["nonce"], 16) == 9
    assert int(post[report["address"]]["balance"], 16) == migrated["after"]["balance_wei"]
    probe = report["native_probe"]
    assert probe["before"] == migrated["after"]
    assert probe["frames"] == ["0x1", "0x1", "0x0"]
    assert probe["status"] == "INSUFFICIENT_TRANSFER_BALANCE"
    assert probe["amount_wei"] == 10**16
    assert probe["after"]["nonce"] == 10
    assert probe["after"]["storage"] == migrated["after"]["storage"]
    assert probe["receiver_delta_wei"] == 0
    for step in [migrated, probe]:
        assert step["gas_status"] == "PAID"
        assert step["receipt"]["payer"].lower() == report["address"]
        assert 0 < step["fee_wei"] == step["gas_used"] * PRICE
        assert step["fee_wei"] <= step["gas_budget_wei"] <= step["before"]["balance_wei"]
        assert step["before"]["balance_wei"] - step["after"]["balance_wei"] == step["fee_wei"]
    assert original == (BUNDLE / "wallet.json").read_bytes()
    for field in ("secretKey", "secret_key", "private_key", "seed"):
        assert field not in json.dumps(report)
    assert cli.main() == 1
    assert "new output" in capsys.readouterr().err


@LOCAL
@pytest.mark.parametrize(
    "field",
    ["block", "blockHash", "address", "nonce", "initial_balance_wei", "local_state_root"],
)
def test_different_step1_evidence_rejected(tmp_path, field):
    from guixu.rehearsal import load_checked

    evidence = portfolio.read(STEP1 / "report.json")
    evidence[field] = {
        "block": 26667368,
        "blockHash": "0x" + "11" * 32,
        "address": "0x" + "22" * 20,
        "nonce": 0,
        "initial_balance_wei": {"snapshot": "0", "eels": "0"},
        "local_state_root": "0x" + "00" * 32,
    }[field]
    (tmp_path / "report.json").write_text(json.dumps(evidence))
    for file in ("input.json", "sandbox.json"):
        (tmp_path / file).symlink_to(STEP1 / file)
    with pytest.raises(ValueError):
        load_checked(BUNDLE, tmp_path)


@pytest.mark.parametrize(
    ("gas_budget", "amount", "expected"),
    [
        (BALANCE + 1, 0, "INSUFFICIENT_GAS_FUNDS"),
        (1, 10**16, "INSUFFICIENT_TRANSFER_BALANCE"),
        (BALANCE, 1, "INSUFFICIENT_AFTER_GAS_RESERVATION"),
        (BALANCE, 0, "SUFFICIENT"),
    ],
)
def test_exact_funding_boundaries(gas_budget, amount, expected):
    from guixu.rehearsal import funding

    assert funding(BALANCE, gas_budget, amount) == expected


@LOCAL
def test_fee_cap_one_wei_short_rejected_before_proofs():
    evidence, header, alloc = rehearsal.load_checked(BUNDLE, STEP1)
    address = evidence["address"]
    plan = rehearsal.prepare(address, 8, PRICE)
    state = rehearsal.authorized_copy(alloc, address, plan)
    # This admission-only negative control changes the fee cap. No proof is evaluated.
    wire = plan["migration"]["wire"]
    wire["maxFee"] = hex(int(wire["maxFee"], 16) - 1)
    after, step = rehearsal.execute_step(header, state, plan, address, "migration")
    assert step["status"] == "REJECTED"
    assert step["gas_status"] == "GAS_FEE_CAP_TOO_LOW"
    assert "InsufficientMaxFeeError" in step["rejected"][0]["error"]
    assert step["gas_used"] == step["fee_wei"] == 0 and not step["frames"]
    assert rehearsal.account(after, address) == rehearsal.account(state, address)
    assert step["before"] == step["after"]


@pytest.fixture(scope="module")
def executed():
    evidence, header, alloc = rehearsal.load_checked(BUNDLE, STEP1)
    address = evidence["address"]
    plan = rehearsal.prepare(address, evidence["nonce"], PRICE)
    state = rehearsal.authorized_copy(alloc, address, plan)
    output, result = rehearsal.transition(header, state, plan["migration"]["wire"])
    return header, state, plan, address, output, result


@LOCAL
@pytest.mark.parametrize("change", ["funding", "nonce", "payer", "self_check", "frame"])
def test_cannot_claim_success_after_corruption(change, monkeypatch, executed):
    header, state, plan, address, output, result = deepcopy(executed)
    sender = output[address]
    if change == "funding":
        sender["balance"] = hex(BALANCE)
    if change == "nonce":
        sender["nonce"] = "0x8"
    if change == "payer":
        result["receipts"][0]["payer"] = plan["wallet"]
    if change == "self_check":
        sender["storage"].clear()
    if change == "frame":
        result["receipts"][0]["frameReceipts"][0]["status"] = "0x0"
    monkeypatch.setattr(rehearsal, "transition", lambda *_: (output, result))
    with pytest.raises(ValueError):
        rehearsal.execute_step(header, state, plan, address, "migration")


@LOCAL
@pytest.mark.parametrize("limit", [1, 3_100_000])
def test_signed_gas_controls_do_not_change_the_snapshot(limit):
    evidence, header, alloc = rehearsal.load_checked(BUNDLE, STEP1)
    address = evidence["address"]
    plan = rehearsal.prepare(address, evidence["nonce"], PRICE, migration_gas_limit=limit)
    state = rehearsal.authorized_copy(alloc, address, plan)
    _, step = rehearsal.execute_step(header, state, plan, address, "migration")
    assert step["before"]["balance_wei"] == BALANCE
    assert step["before"]["nonce"] == 8
    assert step["before"]["storage"] == step["after"]["storage"] == {}
    assert step["before"]["code"] == step["after"]["code"]
    if limit == 1:
        assert step["status"] == "FRAME_GAS_LIMIT_REACHED"
        assert step["frames"] == ["0x1", "0x1", "0x1", "0x0", "0x2"]
        assert step["gas_status"] == "PAID"
        assert step["after"]["nonce"] == 9 and step["fee_wei"] > 0
    else:
        assert step["status"] == "REJECTED"
        assert step["gas_budget_wei"] > BALANCE
        assert step["gas_status"] == "INSUFFICIENT_GAS_FUNDS"
        assert step["before"] == step["after"] and step["fee_wei"] == 0


@LOCAL
def test_small_transfer_settles_without_topping_up_and_views_are_replayed(tmp_path):
    dest = tmp_path / "snapshot"
    report = rehearsal.rehearse(BUNDLE, STEP1, dest, assume_old_key_authorized=True)
    small = report["small_probe"]
    assert small["before"] == report["migration"]["after"] == report["native_probe"]["before"]
    assert small["status"] == "SUCCESS"
    assert small["frames"] == ["0x1"] * 3
    assert small["receiver_delta_wei"] == small["amount_wei"] == 10**13
    assert small["after"]["storage"] == small["before"]["storage"]
    assert small["fee_wei"] == small["gas_used"] * PRICE > 0
    assert small["before"]["balance_wei"] - small["after"]["balance_wei"] == (
        10**13 + small["fee_wei"]
    )
    assert small["after"]["nonce"] == 10
    views = report["post_migration_views"]
    assert (views["matched"], views["mismatched"], views["unverified"]) == (28, 0, 1)
    assert len(views["checks"]) == 29
    assert views["checks"][0]["balance_check"]["balance_raw"] == "251648"
    html = (dest / "report.html").read_text()
    assert "0.00001" in html and "0.01" in html and "余额不足" in html
    assert "假设" in html and "未验证" in html and "USDC" in html
    assert report["address"] in html and str(report["block"]) in html
    assert small["receipt"]["transactionHash"] in html


@LOCAL
@pytest.mark.parametrize("change", ["receiver", "other_account", "receipt"])
def test_small_probe_requires_actual_credit_and_no_other_changes(change, monkeypatch, executed):
    header, _, plan, address, migrated, _ = executed
    assert "small_probe" in plan
    after, result = rehearsal.transition(header, migrated, plan["small_probe"]["wire"])
    if change == "receiver":
        after[plan["recipient"]]["balance"] = "0x1"
    elif change == "other_account":
        after[plan["wallet"]]["balance"] = "0x1"
    else:
        result["receipts"][0]["frameReceipts"][-1]["status"] = "0x0"
    monkeypatch.setattr(rehearsal, "transition", lambda *_: (after, result))
    with pytest.raises(ValueError):
        rehearsal.execute_step(header, migrated, plan, address, "small_probe")
