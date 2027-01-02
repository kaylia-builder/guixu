"""Replay a complete web discovery with public proofs, substituting only the transport."""

import json
from pathlib import Path

import pytest

from guixu import discovery, fork, mainnet, token_ops, web
from guixu.mainnet import word


@pytest.fixture()
def transport(monkeypatch, pinned_eels):
    data = json.loads(Path("fixtures/mainnet/26679832/erc1155.json").read_text())
    rows = {r["address"]: r for r in data["snapshots"]}
    owner = next(iter(rows))
    unit = data["item"]
    token = unit["contract"]
    h = rows[owner]["header"]
    qs = token_ops.views(unit, owner)
    answers = {(q["to"], q["data"]): data["refs"][k] for k, q in qs.items()}
    plan = [dict(qs["receiver"], label="ERC-1155 receiver")]
    monkeypatch.setattr(fork, "default_plan", lambda *_: plan)
    seen = []
    conditions = {}

    def rpc(url, method, *args):
        assert url == web.PROVIDERS["drpc"][1]
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBlockByNumber":
            assert args == ("finalized", False)
            return h
        if method == "eth_getLogs":
            if conditions.get("offline"):
                raise mainnet.RPCFailure("eth_getLogs: HTTP 503")
            if args[0]["toBlock"] != h["number"]:
                return []
            common = {"blockNumber": h["number"], "removed": False, "address": token}
            op = word(unit["operator"])
            if args[0]["topics"][0] == [discovery.SINGLE, discovery.BATCH]:
                return [
                    dict(
                        common,
                        topics=[discovery.SINGLE, op, word("0"), word(owner)],
                        data=word(unit["tokenId"]) + word("1")[2:],
                    )
                ]
            return [dict(common, topics=[discovery.ALL, word(owner), op], data=word("1"))]
        assert args[-1] == {"blockHash": h["hash"], "requireCanonical": True}
        if method == "eth_call":
            q = args[0]
            if q["data"] == qs["sender"]["data"] and conditions.get("wrong"):
                return word("2")
            return answers.get((q["to"], q["data"]), word("0"))
        row = rows[args[0]]
        if method == "eth_getStorageAt":
            return row["storage"][word(args[1])]
        if method == "eth_getProof":
            seen.append((args[0], args[1]))
            proof = row["proof"]
            if conditions.get("incomplete") and args[0] == token:
                return dict(proof, storageProof=[])
            return dict(
                proof,
                storageProof=[s for s in proof["storageProof"] if word(s["key"]) in args[1]],
            )
        return row[
            {
                "eth_getBalance": "balance",
                "eth_getCode": "code",
                "eth_getTransactionCount": "nonce",
            }[method]
        ]

    monkeypatch.setattr(mainnet, "rpc", rpc)
    monkeypatch.setattr(fork, "rpc", rpc)
    return owner, unit, rows, seen, conditions


def test_discovered_erc1155_and_authority_are_proved_before_freeze(transport):
    owner, unit, rows, seen, _ = transport
    with web.Server(0) as app:
        code, r = app.check(
            "session",
            "/api/sandbox",
            {
                "X-Public-Address": owner,
                "X-Guixu-Provider": "drpc",
                "X-Guixu-Assets": "extended",
            },
        )
        assert code == 200, r
        inv = r["inventory"]
        assert inv and inv["scan"]["status"] == "SCANNED"
        assert len(inv["verified"]) == 1 and inv["verified"][0]["item"] == unit
        assert inv["verified"][0]["before"] == {"sender": "1", "receiver": "0", "operator": "1"}
        assert dict(seen) == {addr: sorted(row["storage"]) for addr, row in rows.items()}
        saved = json.loads(app.snapshots[r["snapshot"]][2])
        assert saved["inventory"] == inv and r["proofScope"] == dict(seen)
        assert len(saved["queries"]) == len(r["checks"]) == 1


@pytest.mark.parametrize("fault", ["wrong", "incomplete"])
def test_asset_mismatch_aborts_entire_build(transport, fault):
    owner, _, _, _, conditions = transport
    conditions[fault] = True
    saved = []
    code, r = web.read_account(
        owner, build=True, discover=True, provider="drpc", save=saved.append
    )
    assert code == 502 and not saved and "sandbox" not in r


def test_discovery_outage_keeps_only_proved_scope(transport):
    owner, _, _, _, conditions = transport
    conditions["offline"] = True
    code, r = web.read_account(owner, build=True, discover=True, provider="drpc")
    assert code == 200, r
    assert not r["inventory"]["verified"]
    assert r["inventory"]["scan"]["status"] == "UNAVAILABLE"
    assert r["inventory"]["scan"]["failedQueries"] == 12


def test_invalid_scope_rejected_before_network(monkeypatch):
    monkeypatch.setattr(mainnet, "rpc", lambda *_: pytest.fail("no RPC"))
    with web.Server(0) as app:
        status, response = app.check(
            "session",
            "/api/sandbox",
            {"X-Public-Address": "0x" + "23" * 20, "X-Guixu-Assets": "unlimited"},
        )
        assert status == 400 and "范围" in response["error"]


def test_confirmed_calls_reused_only_inside_this_snapshot(transport, monkeypatch):
    owner, unit, _, _, _ = transport
    receiver = token_ops.views(unit, owner)["receiver"]
    hits = []
    rpc = fork.rpc

    def counting(url, method, *args):
        if (
            method == "eth_call"
            and args[0]["to"] == receiver["to"]
            and args[0]["data"] == receiver["data"]
        ):
            hits.append(args)
        return rpc(url, method, *args)

    monkeypatch.setattr(fork, "rpc", counting)
    for i in (1, 2):
        saved = []
        status, report = web.read_account(
            owner, build=True, discover=True, provider="drpc", save=saved.append
        )
        assert status == 200
        assert len(hits) == i  # the confirmed receiver call covers the identical plan entry
        assert saved[0]["values"] == [word("0")]
        assert report["checks"][0]["value"] == "0"
        assert report["readProfile"]["stages"]["replay"]["reusedCalls"] == 1


def test_duplicate_confirmations_share_execution_but_not_verdict(monkeypatch):
    from guixu import inventory

    owner = "0x" + "12" * 20
    unit = token_ops.asset("ERC-20", "0x" + "34" * 20)
    entry = {"item": unit, "before": {"sender": "1", "receiver": "0"}}
    calls = []

    def execute(header, state, caller, queries):
        calls.append(queries)
        return [{"value": word(str(v)), "error": None} for v in (1, 0)]

    monkeypatch.setattr(token_ops, "execute", execute)
    inventory.confirm({}, {}, owner, {"verified": [entry, entry]})
    assert len(calls) == 1 and len(calls[0]) == 2
    wrong = dict(entry, before=dict(entry["before"], sender="2"))
    with pytest.raises(ValueError, match="asset"):
        inventory.confirm({}, {}, owner, {"verified": [entry, wrong]})
