"""End-to-end public proof archives. Nothing in this file may call a remote provider."""

import json
import secrets
from pathlib import Path

import pytest

from guixu import assets, conditional, fork, mainnet, web


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("offline examples must never issue an RPC")

    monkeypatch.setattr(fork, "rpc", forbidden)
    monkeypatch.setattr(mainnet, "rpc", forbidden)


def check(server, owner, key):
    return server.check(owner, "/api/sample", {"X-Guixu-Sample": key})


def test_sample_endpoint_rejects_unlisted_ids():
    with web.Server(0) as app:
        for key in ("", "unknown", "../core", "../.guixu/eels"):
            status, data = check(app, "owner", key)
            assert status == 400 and "snapshot" not in data
        assert not app.snapshots


def test_core_offline_sample_requires_new_authorization_assumption(pinned_eels):
    owner = secrets.token_hex(32)
    with web.Server(0) as app:
        code, d = check(app, owner, "core")
        assert code == 200, d
        assert d["source"] == "PUBLIC_ARCHIVE" and d["provider"] == "dRPC"
        assert d["address"] == "0x" + "0" * 36 + "dead"
        assert d["block"] == 26679768 and len(d["checks"]) == 8
        assert d["sandbox"]["accounts"] == 7 and d["sandbox"]["slots"] == 12
        assert "离线" in str(d["review"]) and "migration" not in d
        headers = {
            "X-Snapshot": d["snapshot"],
            "X-Public-Address": d["address"],
            "X-Block-Hash": d["hash"],
        }
        assert app.rehearse(owner, headers)[0] == 400
        headers["X-Assume-Authorization"] = "yes"
        assert app.rehearse("someone-else", headers)[0] == 404
        code, r = app.rehearse(owner, headers)
        assert code == 200 and r["source"] == "PUBLIC_ARCHIVE"
        assert r["migration"]["status"] == "SUCCESS" and r["views"] == 8
        assert r["assets"]["WETH"]["direct"]["status"] == "SETTLED"
        assert r["initial"]["balance_wei"] == d["balanceWei"]
        assert r["localRoot"] == d["localRoot"] and "snapshot" not in r


@pytest.mark.parametrize(
    "key,standard",
    [
        ("erc1155", "ERC-1155"),
        ("erc721", "ERC-721"),
        ("weth-limited", "ERC-20"),
        ("usdc", "ERC-20"),
        ("bayc", "ERC-721"),
        ("weth-unlimited", "ERC-20"),
    ],
)
def test_real_asset_branches(key, standard, pinned_eels):
    with web.Server(0) as app:
        status, data = check(app, "owner", key)
        assert status == 200, data
        assert len(data["inventory"]["verified"]) == 1
        frozen = json.loads(app.snapshots[data["snapshot"]][2])
    result = conditional.run(frozen)
    assert result["executionChain"] == 31337
    assert result["migration"]["status"] == "SUCCESS"
    assert result["assetResults"][0]["status"] == "VERIFIED", result["assetResults"][0][
        "operations"
    ]
    r = result["assetResults"][0]
    assert r["item"]["standard"] == standard and r["afterMigration"] == r["before"]
    ops = r["operations"]
    assert ops["direct"]["receipt"]["payer"] == data["address"]
    assert int(ops["direct"]["after"]["receiver"]) == int(r["before"]["receiver"]) + 1
    assert ops["rollback"]["after"] == r["before"] == ops["revokeRollback"]["after"]
    assert ops["use"]["after"] == ops["restoredUse"]["after"]
    assert ops["use"]["receipt"] is None and ops["denied"]["receipt"] is None
    review = result["review"]
    assert len(review["positions"]) == 1
    position = review["positions"][0]
    assert position["contract"] == r["item"]["contract"]
    assert position["transfer"] == "条件模拟"
    assert position["operator"] == r["item"]["operator"]
    details = review["groups"][position["group"]]
    assert next(s for s in details if s["label"] == "撤销后使用")["status"] == "按预期拒绝"
    assert not any(s["status"] == "失败" for s in details)
    assert any(s["code"] == "ACTIVE_GRANT" for s in review["risks"])
    assert "不支持全资产发现、ERC-1155" not in str(review)
    assert "未验证 Permit2 使用、NFT、USDC" not in str(result)
    for op in ("direct", "rollback", "revoke", "revokeRollback"):
        item = review["fees"]["token.0." + op]
        assert item["chargedWei"] == str(ops[op]["fee_wei"])
        assert int(item["budgetWei"]) >= int(item["chargedWei"])
    assert review["fees"]["token.0.use"]["chargedWei"] is None
    assert review["fees"]["token.0.use"]["status"] == "CALL_ONLY"
    if key == "usdc":
        assert position["balance"] == "48177.066302 USDC"
        assert "3390 USDC" in position["permission"]
        assert "0.000001 USDC" in str(details)
    if key == "weth-unlimited":
        assert "无限" in position["permission"]
        assert "最小单位" in position["balance"]
    assert (
        ops["denied"]["status"] == "EXPECTED_DENIAL"
        and ops["denied"]["after"] == ops["revoke"]["after"]
    )
    if key == "erc721":
        assert r["before"]["approved"] == r["item"]["operator"]
        assert ops["revoke"]["after"]["approved"] == "0x" + "0" * 40
        assert ops["direct"]["after"]["owner"] == assets.RECEIVER
    if key in ("erc1155", "bayc"):
        assert r["before"]["operator"] == "1" and ops["revoke"]["after"]["operator"] == "0"
    if key in ("weth-limited", "usdc"):
        assert int(ops["use"]["after"]["approval"]) == int(r["before"]["approval"]) - 1
        assert ops["revoke"]["after"]["approval"] == "0"
    if key == "weth-unlimited":
        assert int(ops["use"]["after"]["approval"]) == 2**256 - 1


@pytest.mark.parametrize("fault", ["nonce", "slot", "unknown", "block", "ref"])
def test_tampered_sample_stops_before_simulation(monkeypatch, fault, pinned_eels):
    from guixu import samples

    original = Path.read_text

    def changed(path, *args, **kwargs):
        data = json.loads(original(path, *args, **kwargs))
        if fault == "slot":
            data["snapshots"][1]["proof"]["storageProof"].pop()
        if fault == "nonce":
            data["snapshots"][0]["nonce"] = "0x0"
        if fault == "unknown":
            data["item"]["contract"] = "0x" + "ab" * 20
        if fault == "block":
            data["snapshots"][-1]["header"]["hash"] = "0x" + "11" * 32
        if fault == "ref":
            data["refs"]["receiver"] = mainnet.word("3")
        return json.dumps(data)

    monkeypatch.setattr(samples.Path, "read_text", changed)
    with web.Server(0) as app:
        code, r = check(app, "owner", "erc1155")
        assert code >= 400 and not app.snapshots and "snapshot" not in r


@pytest.mark.parametrize("name,other", [("erc721", "erc1155"), ("weth-limited", "usdc")])
def test_valid_same_block_sample_cannot_be_swapped(monkeypatch, name, other, pinned_eels):
    from guixu import samples

    path = samples.ROOT / "26679832"
    original = Path.read_text

    def swapped(file, *args, **kwargs):
        if file == path / (name + ".json"):
            return original(path / (other + ".json"))
        return original(file, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", swapped)
    with web.Server(0) as app:
        status, response = check(app, "owner", name)
        assert status == 422 and "snapshot" not in response and not app.snapshots
