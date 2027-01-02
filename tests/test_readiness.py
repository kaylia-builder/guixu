"""The local self-check distinguishes readiness of the code from external sign-off."""

import json
from decimal import Decimal

import pytest

from guixu import readiness, web


def test_readiness_never_turns_missing_evidence_into_a_public_pass(monkeypatch):
    monkeypatch.setattr(readiness, "verify_installation", lambda: None)
    monkeypatch.setattr(
        readiness, "exercise", lambda *args: {"status": "PASS", "rpcCalls": 0, "elapsedMs": 200}
    )
    report = readiness.check()
    assert report["local"] == "PASS" and report["p1.6"] == "DEFERRED"
    assert report["public"] == "UNVERIFIED"
    assert report["live"] == "NOT_RUN"
    assert report["walletFlow"] == "NOT_RUN"
    assert len(report["runs"]) == 9 and "demo" in report["runs"]
    assert all(r["estimatedCost"] is None for r in report["runs"].values())
    assert "0x" not in json.dumps(report)


def test_missing_installation_stops_before_any_checks(monkeypatch):
    def absent():
        raise RuntimeError("local path")

    monkeypatch.setattr(readiness, "verify_installation", absent)
    monkeypatch.setattr(readiness, "exercise", lambda *a: pytest.fail("missing engine"))
    report = readiness.check()
    assert report["local"] == "FAIL" and not report["runs"]
    assert "local path" not in json.dumps(report)


def test_one_wrong_result_fails_the_run_and_others_still_execute(monkeypatch):
    monkeypatch.setattr(readiness, "verify_installation", lambda: None)

    def fake(key, provider):
        if key == "usdc":
            raise ValueError("do not log a raw address")
        return {"status": "PASS", "elapsedMs": 1000, "rpcCalls": 22 if key == "live" else 0}

    monkeypatch.setattr(readiness, "exercise", fake)
    report = readiness.check(
        provider="drpc", per_hour=Decimal("3.6"), per_thousand=Decimal("1")
    )
    assert report["local"] == "FAIL" and report["public"] == "UNVERIFIED"
    assert report["walletFlow"] == "PASS"
    assert len(report["runs"]) == 10 and report["runs"]["usdc"]["status"] == "FAIL"
    assert "raw address" not in json.dumps(report)
    assert Decimal(report["runs"]["live"]["estimatedCost"]) == Decimal("0.023")
    assert Decimal(report["runs"]["erc721"]["estimatedCost"]) == Decimal("0.001")


def test_failed_result_is_measured_and_cleared_without_exposing_diagnostics(monkeypatch):
    def fail(*args):
        return 502, {"error": "private details"}, None

    monkeypatch.setattr(readiness.web_worker, "run", fail)
    run = readiness.exercise("erc721", None)
    assert run["status"] == "FAIL" and run["rpcCalls"] == 0
    assert run["clean"] and "private details" not in json.dumps(run)


def test_low_balance_sample_requires_funding_and_actual_settlement():
    result = {
        "sandboxFunding": {"added_wei": "0"},
        "native_probe": {"status": "SUCCESS", "receiver_delta_wei": str(10**16)},
        "review": {"fees": {"native_probe": {"shortfallWei": "0"}}},
    }
    assert readiness.native_ok("core", result)
    assert not readiness.native_ok("usdc", result)
    result["sandboxFunding"]["added_wei"] = "350"
    assert readiness.native_ok("usdc", result)
    result["native_probe"] = {
        "status": "INSUFFICIENT_TRANSFER_BALANCE",
        "receiver_delta_wei": "0",
    }
    assert not readiness.native_ok("erc1155", result)
    result["review"]["fees"]["native_probe"]["shortfallWei"] = "350"
    assert not readiness.native_ok("erc1155", result)
    assert not readiness.native_ok("erc721", result)


def test_live_measurement_uses_a_wallet_outside_the_archive(monkeypatch):
    seen = []

    def read(path, headers, *_):
        seen.append((path, headers))
        return 502, {}, None

    monkeypatch.setattr(readiness.web_worker, "run", read)
    with pytest.raises(ValueError):
        readiness.check(provider="unknown")
    for provider in web.PROVIDERS:
        assert readiness.exercise("live", provider)["status"] == "FAIL"
        path, headers = seen.pop()
        assert path == "/api/rehearsal"
        assert headers["X-Public-Address"] == "0xf977814e90da44bfa03b6295a0616a897441acec"
        assert "X-Guixu-Sample" not in headers
        assert headers["X-Guixu-Provider"] == provider
        assert "X-Guixu-Assets" not in headers
        assert headers["X-Guixu-Consent"] == "rpc"
        assert headers["X-Assume-Authorization"] == "yes"


def test_demo_runs_and_checks_original_and_control_without_rpc(pinned_eels):
    run = readiness.exercise("demo", None)
    assert run["status"] == "PASS" and run["clean"] and run["rpcCalls"] == 0
    assert run["verdict"] == "SUCCESS" and run["block"] == 26679832
    assert run["migrationGas"] == 954848 and run["smallProbe"] == "SUCCESS"
    assert run["largeProbe"] == "INSUFFICIENT_TRANSFER_BALANCE"
    assert run["fundedProbe"] == "SUCCESS"
    assert "0x" not in json.dumps(run)


def test_demo_cannot_pass_from_a_label_without_verified_results(monkeypatch):
    def incomplete(path, headers, *_):
        assert path == "/api/demo" and "X-Public-Address" not in headers
        return 200, {"report": {"status": "SUCCESS", "sections": []}}, None

    monkeypatch.setattr(readiness.web_worker, "run", incomplete)
    run = readiness.exercise("demo", None)
    assert run["status"] == "FAIL" and run["clean"]
