"""Candidate discovery must never equate an event with ownership or a positive allowance."""

import pytest

from guixu.mainnet import word
from guixu.protocol import digest

OWNER = "0x" + "11" * 20
OTHER = "0x" + "22" * 20
A, B, C = ("0x" + x * 20 for x in ("aa", "bb", "cc"))
T = "Transfer(address,address,uint256)"
S = "TransferSingle(address,address,address,uint256,uint256)"
BATCH = "TransferBatch(address,address,address,uint256[],uint256[])"
APPROVAL = "Approval(address,address,uint256)"
ALL = "ApprovalForAll(address,address,bool)"


def log(token, sig, topics, values):
    return {
        "address": token,
        "blockNumber": "0x50",
        "logIndex": "0x1",
        "removed": False,
        "topics": ["0x" + digest(sig.encode()).hex()] + [word(str(t)) for t in topics],
        "data": "0x" + "".join(word(str(t))[2:] for t in values),
    }


def test_detect_all_three_interfaces_and_owner_bound_permissions():
    from guixu import discovery

    logs = [
        log(A, T, [OTHER, OWNER], [18]),
        log(A, APPROVAL, [OWNER, OTHER], [12]),
        log(B, T, [OTHER, OWNER, 0], []),
        log(B, APPROVAL, [OWNER, OTHER, 0], []),
        log(C, ALL, [OWNER, OTHER], [1]),
        log(C, S, [OTHER, OTHER, OWNER], [2**230, 1]),
        log(C, BATCH, [OTHER, OTHER, OWNER], [64, 160, 2, 9, 11, 2, 3, 2]),
    ]
    result = discovery.parse(logs + logs, OWNER, 2, 100)
    assert set(result["tokens"]) == {
        ("ERC-20", A, None),
        ("ERC-721", B, "0"),
        ("ERC-1155", C, str(2**230)),
        ("ERC-1155", C, "9"),
        ("ERC-1155", C, "11"),
    }
    assert result["operators"] == {A: [OTHER], C: [OTHER]}
    assert result["dropped"] == 0


def test_reject_unrelated_removed_future_truncated_and_malformed_events():
    from guixu import discovery

    x = log(A, T, [OTHER, OWNER], [1])
    events = [
        dict(x, removed=True),
        dict(x, blockNumber="0x51"),
        dict(x, blockNumber="0x3"),
        dict(x, address="0x0"),
        dict(x, data="0x1"),
        dict(x, topics=x["topics"][:1]),
        log(C, BATCH, [OTHER, OTHER, OWNER], [64, 128, 1, 7, 2, 1]),
        log(C, BATCH, [OTHER, OTHER, OWNER], [64, 160, 2**255, 1, 2, 0]),
        log(C, BATCH, [OTHER, OTHER, OWNER], [64, 64, 1, 7]),
        log(A, ALL, [OWNER, OTHER], [2]),
        log(B, APPROVAL, [OTHER, OWNER], [100]),
        log(A, T, [OTHER, B], [12]),
        log(C, S, [OWNER, A, B], [5, 1]),
        None,
    ]
    found = discovery.parse(events, OWNER, 4, 80)
    assert not found["tokens"] and not found["operators"]
    assert found["dropped"] >= 7


def test_rpc_logs_are_bounded_and_unavailable_is_not_zero(monkeypatch):
    from guixu import discovery, mainnet

    ranges = []

    def unavailable(url, method, query):
        assert method == "eth_getLogs"
        first, last = (int(query[k], 16) for k in ("fromBlock", "toBlock"))
        assert word(OWNER) in query["topics"]
        ranges.append((first, last))
        raise mainnet.RPCFailure("eth_getLogs: HTTP 503")

    monkeypatch.setattr(mainnet, "rpc", unavailable)
    result = discovery.events("https://eth.drpc.org", OWNER, 1200)
    assert ranges and all(0 <= a <= b <= 1200 and b - a < 100 for a, b in ranges)
    assert max(b for _, b in ranges) == 1200
    assert result["status"] == "UNAVAILABLE" and result["errors"]
    assert not result["tokens"]


@pytest.mark.parametrize("malformed", ["0x01", "0x" + "11" * 32, "0x" + "00" * 20])
def test_invalid_operator_never_becomes_an_action(malformed):
    from guixu import discovery

    r = log(A, APPROVAL, [OWNER, OTHER], [1])
    r["topics"][2] = word(malformed) if len(malformed) == 42 else malformed
    assert discovery.parse([r], OWNER, 1, 90)["operators"] == {}


def test_screen_discovers_held_assets_authorities_and_filters_stale_events(monkeypatch):
    from guixu import discovery, fork, inventory
    from guixu import token_ops as t

    events = discovery.parse(
        [
            log(A, APPROVAL, [OWNER, OTHER], [55]),
            log(B, T, [OTHER, OWNER, 42], []),
            log(B, T, [OTHER, OWNER, 99], []),
            log(C, S, [OTHER, OTHER, OWNER], [100, 1]),
            log(C, ALL, [OWNER, OTHER], [1]),
        ],
        OWNER,
        1,
        100,
    )
    refs = {}

    def put(token, sig, values, value):
        refs[token, t.query(token, sig, *values)["data"]] = word(str(value))

    put(A, "balanceOf(address)", [OWNER], 20)
    put(A, "allowance(address,address)", [OWNER, OTHER], 7)
    put(B, "ownerOf(uint256)", [42], OWNER)
    put(B, "ownerOf(uint256)", [99], OTHER)
    put(B, "getApproved(uint256)", [42], OTHER)
    put(C, "balanceOf(address,uint256)", [OWNER, 100], 1)
    put(C, "isApprovedForAll(address,address)", [OWNER, OTHER], 1)
    tag = {"blockHash": "0x" + "02" * 32, "requireCanonical": True}

    def call(url, caller, q, ref):
        assert tag == ref and caller == OWNER
        return {"error": None, "value": refs.get((q["to"], q["data"]), word("0"))}

    monkeypatch.setattr(fork, "call", call)
    found = inventory.select("test", OWNER, tag, events)
    assert {
        (u["standard"], u["contract"], u["tokenId"], u["permission"], u["operator"])
        for u in found["items"]
    } == {
        ("ERC-20", A, None, "allowance", OTHER),
        ("ERC-721", B, "42", "single", OTHER),
        ("ERC-1155", C, "100", "all", OTHER),
    }
    assert all(u.get("before") is None for u in found["items"])


def test_empty_call_is_not_converted_to_verified_zero(monkeypatch):
    from guixu import fork, inventory

    monkeypatch.setattr(fork, "call", lambda *_: {"error": None, "value": "0x"})
    found = inventory.select("test", OWNER, {}, {"tokens": [], "operators": {}})
    assert not found["items"]
    assert found["unknown"] and any(
        r["contract"].startswith("0xa0b8") for r in found["unknown"]
    )


def test_publicnode_queries_include_contract_scope(monkeypatch):
    from guixu import discovery, mainnet

    def log_query(url, method, q):
        assert q["address"] and "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2" in q["address"]
        return []

    monkeypatch.setattr(mainnet, "rpc", log_query)
    data = discovery.events("https://ethereum-rpc.publicnode.com", OWNER, 9000)
    assert data["contracts"] and data["status"] == "SCANNED" and data["lastBlock"] == 9000


def test_verified_read_back_mismatch_never_creates_inventory(pinned_eels):
    import json
    from pathlib import Path

    from guixu import inventory, mainnet

    record = json.loads(Path("fixtures/mainnet/26679832/erc1155.json").read_text())
    rows = record["snapshots"]
    alloc = {}
    for row in rows:
        alloc.update(mainnet.verified_alloc(row))
    scoped = {
        "verified": [
            {
                "item": record["item"],
                "before": {"sender": "2", "receiver": "0", "operator": "1"},
            }
        ]
    }
    with pytest.raises(ValueError, match="asset"):
        inventory.confirm(rows[0]["header"], alloc, rows[0]["address"], scoped)


def test_long_lived_edition_grant_discovered_without_visible_transfers(monkeypatch):
    from guixu import discovery, fork, inventory, token_ops

    token = next(iter(discovery.EDITIONS))
    target = token_ops.query(
        token, "isApprovedForAll(address,address)", OWNER, discovery.SEAPORT
    )

    def call(url, caller, q, tag):
        return {"error": None, "value": word("1" if q == target else "0")}

    monkeypatch.setattr(fork, "call", call)
    found = inventory.select("test", OWNER, {}, {"tokens": [], "operators": {}})
    assert found["items"] == [token_ops.asset("ERC-1155", token, None, discovery.SEAPORT)]
    assert found["screened"] == len(discovery.KNOWN)


def test_one_edition_with_an_id_is_not_duplicated_as_grant_only(monkeypatch):
    from guixu import discovery, fork, inventory, token_ops

    token = next(iter(discovery.EDITIONS))
    events = discovery.parse([log(token, S, [OTHER, OTHER, OWNER], [33, 1])], OWNER, 1, 90)

    def call(url, caller, q, tag):
        return {"error": None, "value": word("1" if q["to"] == token else "0")}

    monkeypatch.setattr(fork, "call", call)
    found = inventory.select("test", OWNER, {}, events)
    assert found["items"] == [token_ops.asset("ERC-1155", token, "33", discovery.SEAPORT)]


def test_unavailable_nft_indexes_are_distinguishable_in_the_report(monkeypatch):
    from guixu import discovery, fork, inventory, token_ops

    token = next(iter(discovery.COLLECTIONS))
    count = token_ops.query(token, "balanceOf(address)", OWNER)
    ids = [
        token_ops.query(token, "tokenOfOwnerByIndex(address,uint256)", OWNER, i)
        for i in range(2)
    ]

    def call(url, caller, q, tag):
        if q in ids:
            return {"error": "Revert"}
        return {"error": None, "value": word("2" if q == count else "0")}

    monkeypatch.setattr(fork, "call", call)
    found = inventory.select("test", OWNER, {}, {"tokens": [], "operators": {}})
    assert not found["items"] and len(found["unknown"]) == 2
    for index, gap in enumerate(found["unknown"]):
        assert gap["tokenId"] is None and f"索引 {index}" in gap["reason"]
