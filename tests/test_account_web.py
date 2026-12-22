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
