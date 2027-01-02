"""Transport counters reflect attempts on the wire, not logical reads or cache hits."""

import io
import json
from functools import partial
from urllib.error import HTTPError

import pytest

from guixu import fork, initial, mainnet, runtime, web


def response(**fields):
    return io.BytesIO(json.dumps(dict(jsonrpc="2.0", id=1, **fields)).encode())


def test_read_profile_counts_parallel_attempts_and_both_retry_layers(monkeypatch):
    sent = []

    def transport(req, timeout):
        sent.append(req.data)
        if len(sent) == 1:
            raise ConnectionResetError()
        if len(sent) == 2:
            raise HTTPError(req.full_url, 503, "", {}, None)
        return response(result="ok")

    monkeypatch.setattr(mainnet, "urlopen", transport)
    monkeypatch.setattr(mainnet.time, "sleep", lambda _: None)
    profile = runtime.ReadProfile()
    proofs = initial.ProofReader()
    url = "https://node.invalid/secret"
    read = partial(
        proofs,
        mainnet.rpc,
        url,
        "eth_getProof",
        "wallet",
        [],
        {
            "blockHash": "block",
            "requireCanonical": True,
        },
    )
    with runtime.Meter() as meter:
        with profile.stage("proofs"):
            assert read() == read() == "ok"
        with profile.stage("replay"):
            fork.parallel(lambda _: fork.rpc(url, "eth_call"), range(8))
        mainnet.rpc(url, "eth_chainId")
    assert meter.calls == len(sent) == 12
    assert sent[0] == sent[1] == sent[2]
    summary = profile.summary()
    assert "wallet" not in str(summary) and "secret" not in str(summary)
    stages = summary["stages"]
    assert stages["proofs"]["rpcCalls"] == 3
    assert stages["proofs"]["rpcFailures"] == stages["proofs"]["rpcRetries"] == 2
    assert stages["replay"]["rpcCalls"] == 8
    assert stages["replay"]["rpcFailures"] == stages["replay"]["rpcRetries"] == 0


def test_profile_counts_rejected_responses_but_not_budget_denials(monkeypatch):
    replies = iter(
        [
            response(error={"code": 3, "data": "0xab"}),
            response(error={"code": -32602}),
            io.BytesIO(b"invalid"),
            response(result=None),
        ]
    )
    monkeypatch.setattr(mainnet, "urlopen", lambda *_a, **_kw: next(replies))
    profile = runtime.ReadProfile()
    with runtime.Meter(max_calls=4), pytest.raises(runtime.Limit), profile.stage("discover"):
        for error in [
            mainnet.CallReverted,
            mainnet.RPCFailure,
            mainnet.RPCFailure,
            mainnet.RPCFailure,
        ]:
            with pytest.raises(error):
                mainnet.rpc("https://node.invalid", "eth_call")
        mainnet.rpc("https://node.invalid", "eth_call")
    row = profile.summary()["stages"]["discover"]
    assert row["rpcCalls"] == 4 and row["rpcFailures"] == 3
    assert row["rpcReverts"] == 1 and row["rpcRetries"] == 0
    assert row["failed"]


def test_failed_account_includes_only_started_stages(monkeypatch):
    monkeypatch.setattr(web, "local_executor", lambda: True)
    monkeypatch.setattr(mainnet, "urlopen", lambda *a, **kw: response(result=None))
    code, data = web.read_account("0x" + "12" * 20, build=True)
    assert code == 502 and "sandbox" not in data
    assert "readProfile" in data
    result = data["readProfile"]
    assert result["slowestStage"] is None
    assert list(result["stages"]) == ["account"]
    assert result["stages"]["account"]["rpcFailures"] == 1


@pytest.mark.parametrize("timeout", [False, True])
def test_partial_read_profile_survives_service_limits(monkeypatch, timeout):
    monkeypatch.setattr(web, "local_executor", lambda: True)

    def transport(*args, **kwargs):
        meter = runtime.CURRENT.get()
        if timeout:
            meter.deadline = 0
        else:
            meter.max_bytes = 1
        return response(result="0x1")

    monkeypatch.setattr(mainnet, "urlopen", transport)
    app = web.Service()
    code, data = app.check("tab", "/api/sandbox", {"X-Public-Address": "0x" + "12" * 20})
    assert code == (504 if timeout else 503)
    assert "error" in data and not app.snapshots
    stages = data["readProfile"]["stages"]
    assert list(stages) == ["account"]
    assert stages["account"]["failed"]
    assert stages["account"]["rpcCalls"] == stages["account"]["rpcFailures"] == 1
