import json
from pathlib import Path

import pytest

from guixu import web


@pytest.mark.parametrize(
    "sample,kind",
    [("wallet", "普通账户候选"), ("contract", "合约账户"), ("account", "委托账户")],
)
def test_read_public_account(monkeypatch, sample, kind):
    snapshot = json.loads(Path(f"fixtures/mainnet/26667143/{sample}.json").read_text())
    monkeypatch.setattr(web.mainnet, "capture", lambda *_: snapshot)
    status, d = web.read_account(snapshot["address"])
    assert status == 200 and d["kind"] == kind and d["block"] == 26667143
    assert d["balanceWei"] == str(int(snapshot["balance"], 16))
    snapshot["balance"] = "0x1"
    assert web.read_account(snapshot["address"])[0] == 502


def test_no_private_key_sent(monkeypatch):
    monkeypatch.setattr(web.mainnet, "capture", lambda *_: pytest.fail("unexpected RPC"))
    assert web.read_account("0x" + "ab" * 32)[0] == 400


@pytest.mark.parametrize("sample,kind", [("contract", "合约账户"), ("account", "委托账户")])
def test_unsupported_wallet_preserves_verified_identity_without_inventing_assets(
    monkeypatch, sample, kind
):
    snapshot = json.loads(Path(f"fixtures/mainnet/26667143/{sample}.json").read_text())
    monkeypatch.setattr(web.mainnet, "capture", lambda *_: snapshot)
    monkeypatch.setattr(web, "local_executor", lambda: True)

    def unavailable(*args, **kwargs):
        if sample == "contract":
            pytest.fail("nonempty wallet storage cannot be imported from an account proof")
        raise web.initial.Incomplete("委托目标缺失或无可验证代码。")

    monkeypatch.setattr(web.initial, "build", unavailable)
    code, result, state = web.evaluate(
        "/api/sandbox",
        {"X-Public-Address": snapshot["address"], "X-Guixu-Assets": "extended"},
        None,
    )
    assert code == 200 and result["kind"] == kind
    assert result["address"] == snapshot["address"] and result["source"] == "MAINNET"
    assert result["hash"] == snapshot["header"]["hash"]
    assert result["mainnetRoot"] == snapshot["header"]["stateRoot"]
    assert state is None and "sandbox" not in result and "snapshot" not in result
    assert result["review"]["overview"]["mode"] == "ACCOUNT_ONLY"
    assert result["review"]["overview"]["activeGrants"] is None
    assert kind in result["review"]["title"]
    assert result["review"]["fees"] == {}
    snapshot["balance"] = "0x1"
    status, error = web.read_account(snapshot["address"], build=True)
    assert status == 502 and "review" not in error


@pytest.mark.parametrize(
    "prefix,kind", [("ef0100", "委托账户"), ("ef0101", "委托账户"), ("ef0102", "合约账户")]
)
def test_same_delegation_labels_in_both_read_flows(prefix, kind):
    code = "0x" + prefix + "12" * 20
    assert web.account_rehearsal.kind_of(code, "") == kind
    _, result = web.account_record(
        "0x" + "ab" * 20,
        {"balance": "0x0", "nonce": "0x0", "code": code},
        {"number": "0x01", "hash": "0x00"},
        "offline",
        {},
    )
    assert result["kind"] == kind
