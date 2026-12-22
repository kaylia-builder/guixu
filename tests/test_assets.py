import pytest

from guixu import assets


def test_lab(pinned_eels):
    report = assets.lab()
    for token in ("WETH", "NFT"):
        tests = report[token]
        assert tests["direct"]["status"] == "SETTLED"
        assert tests["use"]["status"] == "SETTLED"
        assert tests["revoke"]["after"]["approval"] == "0"
        assert tests["denied"]["status"] == "REVERTED"
        assert tests["rollback"]["status"] == "ROLLED_BACK"
        assert tests["rollback"]["before"] == tests["rollback"]["after"]
    assert report["WETH"]["use"]["after"]["approval"] == "2"
    assert report["NFT"]["direct"]["after"]["owner"] == assets.RECEIVER
    assert report["WETH"]["excess"]["status"] == "REVERTED"


def test_missing():
    with pytest.raises(ValueError, match="missing"):
        assets.read_state({}, assets.WETH, "0x1", assets.PERMIT2)


def public_sample(name):
    import json
    from pathlib import Path

    from guixu import conditional, mainnet, sandbox, snapshot

    w, t = json.loads(Path("fixtures/mainnet/26678841", name + ".json").read_text())
    h = w["header"]
    a = w["address"]
    alloc = mainnet.verified_alloc(w) | mainnet.verified_alloc(t, h["hash"])
    output = sandbox.import_alloc(sandbox.engine_path(), h, alloc)
    snapshot.checked_alloc(alloc, output)
    keys = assets.slots(assets.WETH, a, assets.PERMIT2)
    queries = ["70a08231" + mainnet.word(owner)[2:] for owner in (a, assets.RECEIVER)]
    queries.append("dd62ed3e" + mainnet.word(a)[2:] + mainnet.word(assets.PERMIT2)[2:])
    return conditional.run(
        {
            "address": a,
            "header": h,
            "alloc": alloc,
            "root": output["result"]["stateRoot"],
            "queries": [{"to": assets.WETH, "data": "0x" + x} for x in queries],
            "values": [t["storage"][k] for k in keys],
        }
    )


@pytest.mark.parametrize("name,status", [("dead-weth", "SETTLED"), ("weth", "REVERTED")])
def test_public(name, status, pinned_eels):
    result = public_sample(name)
    ops = result["assets"]["WETH"]
    assert ops["direct"]["status"] == status
    assert "revoke" not in ops
    if status == "SETTLED":
        assert ops["rollback"]["before"] == ops["rollback"]["after"]
        assert ops["direct"]["after"]["receiver"] == "1"
    else:
        assert ops["direct"]["before"] == ops["direct"]["after"]


if __name__ == "__main__":
    import json

    from guixu.statement import exact

    print(
        json.dumps(
            exact({name: public_sample(name) for name in ("dead-weth", "weth")}),
            indent=2,
            ensure_ascii=False,
        )
    )


def test_unsupported_or_incomplete():
    import json
    from pathlib import Path

    from guixu import mainnet

    w, t = json.loads(Path("fixtures/mainnet/26678841/weth.json").read_text())
    state = mainnet.verified_alloc(t, w["header"]["hash"])
    state[assets.WETH]["storage"].pop(assets.slot(assets.RECEIVER, "3"))
    with pytest.raises(ValueError, match="missing proof"):
        assets.read_state(state, assets.WETH, w["address"], assets.PERMIT2)
    state[assets.WETH]["code"] = "0x00"
    with pytest.raises(ValueError, match="unsupported"):
        assets.read_state(state, assets.WETH, w["address"], assets.PERMIT2)
