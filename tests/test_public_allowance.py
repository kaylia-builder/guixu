from guixu import public_allowance


def test_existing_allowance(pinned_eels):
    r = public_allowance.replay()
    ops = r["assets"]["WETH"]
    assert int(ops["use"]["before"]["approval"]) == 2**256 - 1
    assert ops["use"]["after"]["approval"] == ops["use"]["before"]["approval"]
    assert ops["use"]["after"]["receiver"] == "1"
    assert ops["use"]["after"] == ops["direct"]["after"]
    assert ops["use"]["receipt"] is None
    assert ops["revoke"]["after"]["approval"] == "0"
    assert ops["denied"]["before"] == ops["revoke"]["after"] == ops["denied"]["after"]
    assert ops["denied"]["error"] == "Revert"
    assert ops["restoredUse"]["after"] == ops["use"]["after"]
    assert ops["revokeRollback"]["after"] == ops["revokeRollback"]["before"]
    assert "失败" not in r["review"]["title"]
    details = r["review"]["groups"]["WETH"]
    assert next(x for x in details if x["label"] == "撤销后使用")["status"] == "按预期拒绝"


def test_missing_approval_is_not_zero(tmp_path, pinned_eels):
    import json

    import pytest

    from guixu import assets
    from guixu.public_allowance import OWNER, SPENDER

    data = json.loads(public_allowance.FILE.read_text())
    token = data[1]
    key = assets.slots(assets.WETH, OWNER, SPENDER)[2]
    del token["storage"][key]
    token["proof"]["storageProof"] = [
        p for p in token["proof"]["storageProof"] if int(p["key"], 16) != int(key, 16)
    ]
    path = tmp_path / "incomplete.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="missing proof slots"):
        public_allowance.replay(path)


def test_altered_approval_proof(tmp_path):
    import json

    import pytest

    from guixu import assets

    data = json.loads(public_allowance.FILE.read_text())
    token = data[1]
    key = assets.slots(assets.WETH, public_allowance.OWNER, public_allowance.SPENDER)[2]
    entry = next(p for p in token["proof"]["storageProof"] if int(p["key"], 16) == int(key, 16))
    entry["proof"][-1] = entry["proof"][-1][:-2] + "00"
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="proof"):
        public_allowance.replay(path)


def test_unrelated_empty_revert(monkeypatch, pinned_eels):
    import json

    import pytest

    from guixu import assets, mainnet

    _, token = json.loads(public_allowance.FILE.read_text())
    state = mainnet.verified_alloc(token, public_allowance.BLOCK_HASH)
    key = assets.slots(assets.WETH, public_allowance.OWNER, public_allowance.SPENDER)[2]
    state[assets.WETH]["storage"][key] = mainnet.word("0")
    monkeypatch.setattr(
        public_allowance.portfolio,
        "execute",
        lambda *a, **kw: [
            {"error": "Revert", "value": "0x", "logs": [], "writes": {}, "revertPc": 1}
        ],
    )
    with pytest.raises(ValueError, match="denial"):
        public_allowance.use(token["header"], state, True)
