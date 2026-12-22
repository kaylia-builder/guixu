"""ABI and proof-backed message checks, including old public samples."""

import json
from pathlib import Path

import pytest

from guixu import assets, mainnet, public_allowance, public_nft
from guixu.mainnet import word

OWNER = public_nft.OWNER
OPERATOR = public_nft.OPERATOR
RECEIVER = assets.RECEIVER


def sample(path):
    rows = json.loads(Path(path).read_text())
    h = rows[0]["header"]
    alloc = {}
    for row in rows:
        alloc.update(mainnet.verified_alloc(row, h["hash"]))
    return h, alloc


def test_erc1155_only_transfers_one_exact_id_to_local_sink():
    from guixu import token_ops as t

    n = 2**220 + 1
    unit = t.asset("ERC-1155", public_nft.TOKEN, str(n), OPERATOR)
    assert t.action(unit, OWNER, "direct") == {
        "to": public_nft.TOKEN,
        "data": "0xf242432a"
        + "".join(word(str(v))[2:] for v in [OWNER, RECEIVER, n, 1, 160, 0]),
    }
    assert (
        t.action(unit, OWNER, "revoke")["data"] == "0xa22cb465" + word(OPERATOR)[2:] + "0" * 64
    )
    assert t.action(unit, OWNER, "use") == t.action(unit, OWNER, "direct")
    assert unit["tokenId"] == str(n)


def test_single_erc721_approval_is_not_a_collection_grant():
    from guixu import token_ops as t

    item = t.asset("ERC-721", public_nft.TOKEN, "0", OPERATOR, single=True)
    assert t.action(item, OWNER, "revoke")["data"] == "0x095ea7b3" + "0" * 128
    assert (
        t.action(item, OWNER, "direct")["data"]
        == "0x23b872dd" + word(OWNER)[2:] + word(RECEIVER)[2:] + "0" * 64
    )
    with pytest.raises(ValueError):
        t.asset("ERC-721", public_nft.TOKEN, str(2**256), OPERATOR)
    with pytest.raises(ValueError):
        t.asset("ERC-1155", public_nft.TOKEN, "1", OPERATOR, single=True)


def test_current_owner_and_grant_require_complete_views(pinned_eels):
    from guixu import token_ops as t

    h, state = sample(public_nft.FILE)
    unit = t.asset("ERC-721", public_nft.TOKEN, "518", OPERATOR)
    before = t.read(h, state, OWNER, unit)
    assert before == {
        "sender": "1",
        "receiver": "0",
        "owner": OWNER,
        "approved": "0x" + "00" * 20,
        "operator": "1",
    }
    after, proof = t.message(h, state, OWNER, unit, "direct")
    assert proof["after"]["owner"] == RECEIVER and proof["after"]["sender"] == "0"
    assert t.read(h, after, OWNER, unit) == proof["after"]
    assert t.read(h, state, OWNER, unit) == before
    assert proof["receipt"] is None
    state[unit["contract"]]["storage"].clear()
    with pytest.raises(ValueError):
        t.read(h, state, OWNER, unit)


def test_allowance_message_revert_is_not_a_successful_transfer(pinned_eels):
    from guixu import token_ops as t

    h, state = sample(public_allowance.FILE)
    unit = t.asset("ERC-20", assets.WETH, None, public_allowance.SPENDER)
    a = public_allowance.OWNER
    assert t.read(h, state, a, unit)["approval"] == str(2**256 - 1)
    revoked, record = t.message(h, state, a, unit, "revoke")
    assert record["after"]["approval"] == "0"
    with pytest.raises(ValueError):
        t.message(h, revoked, a, unit, "use")
    same, denied = t.message(h, revoked, a, unit, "denied")
    assert denied["status"] == "EXPECTED_DENIAL" and same == revoked
    assert denied["after"] == denied["before"] and denied["receipt"] is None


def test_unrelated_weth_revert_cannot_count_as_denial(monkeypatch, pinned_eels):
    from guixu import token_ops as t

    h, state = sample(public_allowance.FILE)
    unit = t.asset("ERC-20", assets.WETH, None, public_allowance.SPENDER)
    a = public_allowance.OWNER
    revoked, _ = t.message(h, state, a, unit, "revoke")
    original = t.portfolio.execute

    def wrong(*args, **kwargs):
        results = original(*args, **kwargs)
        if kwargs.get("probe"):
            results[0]["revertPc"] = 1
        return results

    monkeypatch.setattr(t.portfolio, "execute", wrong)
    with pytest.raises(ValueError, match="denial"):
        t.message(h, revoked, a, unit, "denied")


def test_hydration_pins_reads_and_recovers_only_required_slots(monkeypatch, pinned_eels):
    from copy import deepcopy

    from guixu import fork
    from guixu import token_ops as t

    h, actual = sample(public_nft.FILE)
    sparse = deepcopy(actual)
    sparse[public_nft.TOKEN]["storage"] = {}
    calls = []

    def rpc(url, method, token, key, tag):
        assert tag == {"blockHash": h["hash"], "requireCanonical": True}
        assert method == "eth_getStorageAt" and token == public_nft.TOKEN
        calls.append(word(key))
        return actual[token]["storage"][word(key)]

    monkeypatch.setattr(fork, "rpc", rpc)
    u = t.asset("ERC-721", public_nft.TOKEN, "518", OPERATOR)
    state = t.hydrate("unused", h, sparse, OWNER, u)
    assert calls and len(calls) == len(set(calls))
    assert sparse[public_nft.TOKEN]["storage"] == {}
    assert RECEIVER not in state
    assert (
        state[public_nft.TOKEN]["storage"].items()
        <= actual[public_nft.TOKEN]["storage"].items()
    )
    _, r = t.message(h, state, OWNER, u, "use")
    assert r["after"]["owner"] == RECEIVER


def test_decimals_are_never_inferred_from_token_name(pinned_eels):
    from guixu import token_ops as t

    h, state = sample(public_allowance.FILE)
    u = t.asset("ERC-20", assets.WETH, None, public_allowance.SPENDER)
    assert "decimals" not in t.read(h, state, public_allowance.OWNER, u)
    with pytest.raises(ValueError, match="unproven"):
        t.read(h, state, public_allowance.OWNER, dict(u, includeDecimals=True))


@pytest.fixture(scope="module")
def approved_nft(pinned_eels):
    from guixu import rehearsal as engine
    from guixu import token_ops as t

    h, state = sample(public_nft.FILE)
    u = t.asset("ERC-721", public_nft.TOKEN, "518", OPERATOR)
    before = t.read(h, state, OWNER, u)
    row = {"item": u, "before": before}
    plan = engine.prepare(
        OWNER,
        int(state[OWNER]["nonce"], 16),
        int(h["baseFeePerGas"], 16),
        calls=t.plan_calls([row], OWNER),
    )
    migrated, step = engine.execute_step(
        h, engine.authorized_copy(state, OWNER, plan), plan, OWNER, "migration"
    )
    assert step["status"] == "SUCCESS"
    migrated[u["contract"]] = state[u["contract"]]
    public_nft.normalize_wallet(migrated)
    return h, migrated, plan, row


def test_asset_branches_validate_real_receipts_and_consequences(approved_nft):
    from guixu import token_ops as t

    h, state, plan, row = approved_nft
    result = t.exercise(h, state, plan, OWNER, row, 0)
    assert result["status"] == "VERIFIED"
    ops = result["operations"]
    assert ops["direct"]["after"]["owner"] == RECEIVER
    assert ops["revoke"]["after"]["operator"] == "0"
    for key in ("direct", "rollback", "revoke", "revokeRollback"):
        assert ops[key]["receipt"]["payer"] == OWNER
        assert ops[key]["fee_wei"] > 0
        assert ops[key]["before"] == row["before"]
        if "rollback" in key.lower():
            assert ops[key]["after"] == row["before"]
            assert [frame["status"] for frame in ops[key]["receipt"]["frameReceipts"]] == [
                "0x1"
            ] * 3 + ["0x0"]
    assert ops["use"]["after"] == ops["restoredUse"]["after"] == ops["direct"]["after"]
    assert ops["denied"]["status"] == "EXPECTED_DENIAL"
    assert ops["denied"]["receipt"] is None
    assert ops["denied"]["after"] == ops["revoke"]["after"]


def test_unknown_or_impossible_migration_state_cannot_count_as_success(approved_nft):
    from guixu import token_ops as t

    h, state, plan, row = approved_nft
    changed = dict(row, before=dict(row["before"], sender="42"))
    with pytest.raises(ValueError, match="changed"):
        t.exercise(h, state, plan, OWNER, changed, 0)


def test_receipt_log_change_prevents_verified_transfer(approved_nft, monkeypatch):
    from guixu import rehearsal as engine
    from guixu import token_ops as t

    h, state, plan, row = approved_nft
    transition = engine.transition

    def mismatched(*args):
        out, receipt = transition(*args)
        receipt["receipts"][0]["frameReceipts"][2]["logs"] = []
        return out, receipt

    monkeypatch.setattr(engine, "transition", mismatched)
    result = t.exercise(h, state, plan, OWNER, row, 0)
    assert result["status"] != "VERIFIED"
    assert result["operations"]["direct"]["status"] == "UNKNOWN"
    assert "after" not in result["operations"]["direct"]


def test_single_grant_needs_the_collection_grant_slot_to_confirm_denial(pinned_eels):
    from guixu import token_ops as t

    record = json.loads(Path("fixtures/mainnet/26679832/erc721.json").read_text())
    owner = record["snapshots"][0]["address"]
    h = record["snapshots"][0]["header"]
    state = {}
    for snap in record["snapshots"]:
        state.update(mainnet.verified_alloc(snap, h["hash"]))
    u = record["item"]
    assert t.read(h, state, owner, u).get("operator") == "0"
    del state[u["contract"]]["storage"][
        "0x66dc790b3215cb059a31727a1530cc5fb88b7610840b188103335566ba886923"
    ]
    with pytest.raises(ValueError, match="unproven"):
        t.read(h, state, owner, u)


def test_reject_foreign_denial_reason():
    from guixu import token_ops as t

    # A contract error about an unrelated condition must not be treated as proof of revocation.
    u = t.asset("ERC-1155", public_nft.TOKEN, "1", OPERATOR)
    code = "0x08c379a0" + word("32")[2:] + word("3")[2:] + b"bad".hex().ljust(64, "0")
    assert not t.permission_denial(u, {}, {"value": code})


def test_denial_requires_exact_standard_and_canonical_encoding():
    from guixu import token_ops as t

    unit = t.asset("ERC-721", public_nft.TOKEN, "518", OPERATOR)

    def reason(text):
        body = text.encode()
        return {
            "value": "0x08c379a0"
            + word("32")[2:]
            + word(str(len(body)))[2:]
            + body.hex().ljust(((len(body) + 31) // 32) * 64, "0")
        }

    valid = reason("ERC721: transfer caller is not owner nor approved")
    assert t.permission_denial(unit, {}, valid)
    assert not t.permission_denial(unit, {}, reason("ERC20: insufficient allowance"))
    assert not t.permission_denial(
        unit, {}, reason("ERC721: transfer caller is not owner nor approved or paused")
    )
    assert not t.permission_denial(unit, {}, {"value": valid["value"] + "11"})


def test_erc1155_standard_denial_binds_both_parties():
    from guixu import token_ops as t

    unit = t.asset("ERC-1155", public_nft.TOKEN, "590", OPERATOR)
    data = t.query("", "ERC1155MissingApprovalForAll(address,address)", OPERATOR, OWNER)["data"]
    assert t.permission_denial(unit, {}, {"value": data}, owner=OWNER)
    assert not t.permission_denial(unit, {}, {"value": data}, owner=RECEIVER)
    assert not t.permission_denial(unit, {}, {"value": data})


def test_distinct_erc721_grants_for_same_operator_are_not_conflated():
    from guixu import token_ops as t

    single = t.asset("ERC-721", public_nft.TOKEN, "518", OPERATOR, single=True)
    all_tokens = dict(single, permission="all")
    after_single = {"approved": t.ZERO, "operator": "1"}
    after_all = {"approved": OPERATOR, "operator": "0"}
    for unit, view in [(single, after_single), (all_tokens, after_all)]:
        assert not t.has_grant(unit, view)
        assert t.remaining_grant(unit, view)
        assert not t.remaining_grant(unit, {"approved": t.ZERO, "operator": "0"})


@pytest.mark.parametrize(
    ("body", "status", "frame"),
    [
        ("60006000fd", "REVERTED", "0x0"),
        ("600060005260206000f3", "RETURNED_FALSE", "0x1"),
    ],
)
def test_non_settling_tokens_keep_the_signed_receipt_and_fees(pinned_eels, body, status, frame):
    from guixu import rehearsal as engine
    from guixu import token_ops as t
    from guixu.asset_report import describe_operation

    h, state = sample(public_nft.FILE)
    state = {OWNER: state[OWNER]}
    # Local stub: a 36-byte balance call returns 1. Transfers either revert
    # or return false, and neither path changes token state.
    token = "0x" + "bc" * 20
    code = (
        "0x3660241460"
        + format(7 + len(body) // 2, "02x")
        + "57"
        + body
        + "5b600160005260206000f3"
    )
    state[token] = {"code": code, "balance": "0x0", "storage": {}, "nonce": "0x1"}
    u = t.asset("ERC-20", token)
    row = {"item": u, "before": t.read(h, state, OWNER, u)}
    assert row["before"] == {"sender": "1", "receiver": "1"}
    plan = engine.prepare(
        OWNER,
        int(state[OWNER]["nonce"], 16),
        int(h["baseFeePerGas"], 16),
        calls=t.plan_calls([row], OWNER),
    )
    migrated, step = engine.execute_step(
        h, engine.authorized_copy(state, OWNER, plan), plan, OWNER, "migration"
    )
    assert step["status"] == "SUCCESS"
    public_nft.normalize_wallet(migrated)
    r = t.exercise(h, migrated, plan, OWNER, row, 0)
    assert r["status"] == "PARTIAL" and "rollback" not in r["operations"]
    op = r["operations"]["direct"]
    assert op["status"] == status
    assert op["before"] == op["after"] == row["before"]
    assert op["receipt"]["frameReceipts"][-1]["status"] == frame
    assert op["fee_wei"] > 0 and op["post_nonce"] == op["nonce"] + 1
    label, text = describe_operation("direct", op, u, row["before"])
    assert label == "失败" and "余额不足" not in text
