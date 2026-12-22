import pytest

from guixu import public_nft as nft


def test_public_nft(pinned_eels):
    r = nft.replay()
    assert r["before"]["operator"] == 1
    assert r["direct"]["after"]["owner"] == nft.RECEIVER
    assert r["use"]["after"] == r["direct"]["after"]
    assert r["rollback"]["after"] == r["before"]
    assert r["revoke"]["after"]["operator"] == 0
    assert r["denied"]["error"] == "Revert"
    assert r["revokeRollback"]["after"] == r["before"]
    assert r["restoredUse"]["after"] == r["use"]["after"]
    assert r["use"]["receipt"] is None
    assert r["denied"]["after"] == r["revoke"]["after"]
    assert "失败" not in r["review"]["title"]
    details = r["review"]["groups"]["BAYC #518"]
    assert next(x for x in details if x["label"] == "撤销后使用")["status"] == "按预期拒绝"


@pytest.mark.parametrize("fault", ["missing", "wrong", "block", "code"])
def test_reject_unproven(tmp_path, fault):
    import json

    data = json.loads(nft.FILE.read_text())
    token = data[1]
    if fault == "missing":
        token["proof"]["storageProof"].pop()
    elif fault == "wrong":
        token["proof"]["accountProof"] = []
    elif fault == "block":
        token["header"]["hash"] = "0x" + "00" * 32
    else:
        token["code"] = "0x00"
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        nft.load(p)


def test_missing_slot_and_view_write_rejected(pinned_eels):
    h, state, _ = nft.load(nft.FILE)
    assert nft.execute(h, state, [nft.REVOKE])[0]["error"]
    _, probe = nft.message(h, state, nft.OWNER, nft.REVOKE)
    key = next(iter(probe["writes"][nft.TOKEN]))
    del state[nft.TOKEN]["storage"][key]
    with pytest.raises(ValueError, match="missing NFT"):
        nft.message(h, state, nft.OPERATOR, nft.transfer(nft.ID))


def test_unrelated_revert_is_not_denial(monkeypatch):
    monkeypatch.setattr(
        nft,
        "execute",
        lambda *_: [{"error": "Revert", "value": "0x", "logs": [], "writes": {}}],
    )
    with pytest.raises(ValueError, match="reason"):
        nft.message({}, {}, nft.OPERATOR, nft.transfer(nft.ID), True)
