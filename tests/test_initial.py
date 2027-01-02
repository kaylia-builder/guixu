import pytest
from test_snapshot import ADDRESS, make_bundle

from guixu import fork, mainnet, portfolio, sandbox, web


@pytest.fixture
def chain(tmp_path, monkeypatch, request, pinned_eels):
    block = make_bundle(tmp_path, **getattr(request, "param", {}))
    wallet = portfolio.read(tmp_path / "wallet.json")
    rows = {ADDRESS: wallet}
    rows.update({p.stem: portfolio.read(p) for p in (tmp_path / "contracts").glob("*.json")})
    plan = portfolio.read(tmp_path / "plan.json")
    monkeypatch.setattr(fork, "default_plan", lambda *_: plan)

    def rpc(url, method, *args):
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBlockByNumber":
            assert args == ("finalized", False)
            return wallet["header"]
        assert args[-1] == {"blockHash": block, "requireCanonical": True}
        if method == "eth_call":
            return next(iter(rows[args[0]["to"]]["storage"].values()))
        row = rows[args[0]]
        if method == "eth_getStorageAt":
            return row["storage"][mainnet.word(args[1])]
        return row[
            {
                "eth_getBalance": "balance",
                "eth_getCode": "code",
                "eth_getTransactionCount": "nonce",
                "eth_getProof": "proof",
            }[method]
        ]

    monkeypatch.setattr(mainnet, "rpc", rpc)
    monkeypatch.setattr(fork, "rpc", rpc)
    return rows, plan


def test_build(chain):
    status, data = web.read_account(ADDRESS, build=True)
    assert status == 200, data
    assert data["sandbox"]["accounts"] == 3 and data["sandbox"]["slots"] == 2
    assert len(data["sandbox"]["checks"]) == 2
    assert data["sandbox"]["status"] == "VERIFIED_SCOPE"


@pytest.mark.parametrize(
    "fault", ["missing", "wrong", "rpc", "state", "view", "network", "empty"]
)
def test_block_failure(chain, monkeypatch, fault):
    rows, plan = chain
    if fault == "missing":
        rows[plan[0]["to"]]["proof"]["storageProof"] = []
    if fault == "wrong":
        rows[ADDRESS]["balance"] = "0x1"
    if fault == "rpc":
        monkeypatch.setattr(
            mainnet, "rpc", lambda *_: (_ for _ in ()).throw(ValueError("RPC unavailable"))
        )
    if fault == "network":
        monkeypatch.setattr(mainnet, "rpc", lambda *_: "0xa")
    if fault == "state":
        original = sandbox.import_alloc

        def altered(*args):
            out = original(*args)
            out["alloc"][ADDRESS]["nonce"] = "0x0"
            return out

        monkeypatch.setattr(sandbox, "import_alloc", altered)
    if fault in ("view", "empty"):
        monkeypatch.setattr(
            fork,
            "call",
            lambda *_: {
                "value": "0x" if fault == "empty" else mainnet.word("19"),
                "error": None,
            },
        )
    status, data = web.read_account(ADDRESS, build=True)
    assert status >= 400 and data["error"] and "sandbox" not in data


@pytest.mark.parametrize("value", ["", "0x1234", "0x" + "ff" * 32, "0x" + "zz" * 20])
def test_bad_address_never_calls_rpc(monkeypatch, value):
    monkeypatch.setattr(mainnet, "rpc", lambda *_: pytest.fail("unexpected RPC"))
    assert web.read_account(value, build=True)[0] == 400


def test_missing_account(chain):
    rows, plan = chain
    del rows[plan[0]["to"]]
    status, data = web.read_account(ADDRESS, build=True)
    assert status == 502 and "不完整" in data["error"]


def test_proof_address_changed(chain):
    rows, plan = chain
    rows[plan[1]["to"]]["proof"]["address"] = ADDRESS
    status, data = web.read_account(ADDRESS, build=True)
    assert status == 502 and "依赖" in data["error"]


def test_missing_wallet_proof(chain):
    rows, _ = chain
    del rows[ADDRESS]["proof"]["accountProof"]
    status, data = web.read_account(ADDRESS, build=True)
    assert status == 502 and "不完整" in data["error"]


def test_absent(chain, monkeypatch):
    import rlp
    from trie.constants import BLANK_NODE_HASH

    from guixu.protocol import digest, qty, raw

    wallet = chain[0][ADDRESS]
    h = wallet["header"]
    h["stateRoot"] = "0x" + BLANK_NODE_HASH.hex()
    h["hash"] = (
        "0x"
        + digest(
            rlp.encode(
                [(qty if k in mainnet.QUANTITIES else raw)(h[k]) for k in mainnet.HEADER]
            )
        ).hex()
    )
    wallet["proof"]["accountProof"] = []
    with pytest.raises(ValueError, match="account absent"):
        mainnet.verified_alloc(wallet)
    monkeypatch.setattr(mainnet, "capture", lambda *_: wallet)
    assert web.read_account(ADDRESS, build=True)[0] == 404

    # Clients may return zero sentinel hashes when the trie proves absence.
    wallet.update(nonce="0x0", balance="0x0", code="0x")
    wallet["proof"].update(
        balance="0x0", nonce="0x0", codeHash="0x" + "00" * 32, storageHash="0x" + "00" * 32
    )
    code, data = web.read_account(ADDRESS, build=True)
    assert code == 404 and "未找到" in data["error"] and "snapshot" not in data


def test_existing_wallet_with_sentinel_code_hash_is_not_treated_as_absent(chain):
    rows, _ = chain
    rows[ADDRESS]["proof"]["codeHash"] = "0x" + "00" * 32
    status, data = web.read_account(ADDRESS, build=True)
    assert status == 502 and "review" not in data


def test_frozen_rehearsal(chain, monkeypatch):
    saved = []
    code, data = web.read_account(ADDRESS, build=True, save=saved.append)
    assert code == 200 and len(saved) == 1
    from guixu import conditional

    monkeypatch.setattr(fork, "rpc", lambda *_: pytest.fail("unexpected network"))
    monkeypatch.setattr(mainnet, "rpc", lambda *_: pytest.fail("unexpected network"))
    result = conditional.run(saved[0])
    assert result["address"] == ADDRESS and result["hash"] == data["hash"]
    assert result["migration"]["status"] == "SUCCESS"
    assert result["rollback"]["status"] == "FRAME_GAS_LIMIT_REACHED"
    assert result["migration"]["before"]["nonce"] == 8
    assert result["small_probe"]["status"] == "SUCCESS"
    assert result["native_probe"]["status"] == "SUCCESS"
    assert result["views"] == 2
    assert result["assets"]["WETH"]["status"] == "UNKNOWN"
    assert result["rollback"]["frames"] == ["0x1"] * 4 + ["0x0"]
    assert (
        result["rollback"]["before"]["storage"] == result["rollback"]["after"]["storage"] == {}
    )
    assert result["executionChain"] == 31337
    assert (
        result["migration"]["initial_address"]
        == result["migration"]["final_address"]
        == ADDRESS
    )
    state = saved[0]
    state["values"][0] = mainnet.word("999")
    with pytest.raises(ValueError, match="dependency"):
        conditional.run(state)
    del state["alloc"][chain[1][0]["to"]]
    with pytest.raises(ValueError, match="initial state"):
        conditional.run(state)


@pytest.mark.parametrize(
    "chain", [{"balance": 0}, {"balance": 1}, {"balance": 10**18}], indirect=True
)
def test_funding_scenarios(chain):
    from guixu import conditional

    saved = []
    assert web.read_account(ADDRESS, build=True, save=saved.append)[0] == 200
    result = conditional.run(saved[0])
    amount = int(chain[0][ADDRESS]["balance"], 16)
    assert result["initial"]["balance_wei"] == amount
    funds = result["sandboxFunding"]
    assert int(saved[0]["alloc"][ADDRESS]["balance"], 16) == amount
    assert result["migration"]["status"] == "SUCCESS"
    assert result["rollback"]["before"] == result["migration"]["before"]
    assert funds["added_wei"] == max(0, funds["required_wei"] - amount)
    assert bool(funds["added_wei"]) == (amount != 10**18)
    assert funds["balance_wei"] == amount + funds["added_wei"]
    assert result["migration"]["before"]["balance_wei"] == funds["balance_wei"]
    assert result["native_probe"]["receiver_delta_wei"] == 10**16
    assert result["small_probe"]["receiver_delta_wei"] == 10**13
    assert not result["review"]["overview"]["failures"]
    assert result["review"]["fees"]["native_probe"]["shortfallWei"] == "0"
    assert result["review"]["overview"]["balanceEth"] == web.reports.eth(amount)


def test_compare_branches(chain):
    from guixu import conditional

    saved = []
    assert web.read_account(ADDRESS, build=True, save=saved.append)[0] == 200
    result = conditional.run(saved[0])
    success, failure = result["migration"], result["rollback"]
    assert success["before"] == failure["before"]
    assert failure["receipt"]["frameReceipts"][4]["gasUsed"] == "0x1"
    assert failure["after"]["nonce"] == success["after"]["nonce"]
    assert failure["after"]["code"] == failure["before"]["code"]


@pytest.mark.parametrize(
    "response,kind",
    [
        (None, "空结果"),
        ({"error": {"code": -32000, "message": "header not found secret"}}, "区块"),
        ({"error": {"code": -32601}}, "方法"),
        ({"error": {"code": -32005}}, "拒绝"),
        ({}, "空结果"),
    ],
)
def test_rpc_diagnostics(monkeypatch, response, kind):
    import io
    import json

    from guixu import initial

    data = dict(jsonrpc="2.0", id=1, **(response or {}))
    monkeypatch.setattr(
        mainnet, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(data).encode())
    )
    with pytest.raises(ValueError) as exc:
        mainnet.rpc("https://example.invalid", "eth_getProof")
    msg = initial.reason(exc.value)
    assert kind in msg and "eth_getProof" in msg and "secret" not in msg


@pytest.mark.parametrize("fault,label", [(TimeoutError(), "网络连接"), (OSError(), "网络连接")])
def test_transport_failure(monkeypatch, fault, label):
    from guixu import initial

    def fail(*args, **kwargs):
        raise fault

    monkeypatch.setattr(mainnet, "urlopen", fail)
    with pytest.raises(mainnet.RPCFailure) as caught:
        mainnet.rpc("https://example.invalid", "eth_getProof")
    assert label in initial.reason(caught.value)
    assert "本地执行器" in initial.reason(OSError())
    assert "证明无效" in initial.reason(ValueError("storage proof mismatch"))


@pytest.mark.parametrize("failures,success", [(1, True), (2, False)])
def test_proof_retry_budget(chain, monkeypatch, failures, success):
    import time
    from urllib.error import HTTPError

    original = fork.rpc
    calls = []

    def rpc(url, method, *args):
        if method == "eth_getProof":
            calls.append(args)
            if len(calls) <= failures:
                raise mainnet.RPCFailure("eth_getProof: HTTP 500") from HTTPError(
                    url, 500, "", {}, None
                )
        return original(url, method, *args)

    monkeypatch.setattr(fork, "rpc", rpc)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    saved = []
    status, data = web.read_account(ADDRESS, build=True, save=saved.append)
    assert calls[0] == calls[1]
    assert bool(saved) == success
    if success:
        assert status == 200 and len(data["sandbox"]["proofRetries"]) == 1
    else:
        assert status == 502 and len(calls) == 2 and "HTTP 500" in data["error"]


def test_each_exact_proof_only_once_per_build(chain, monkeypatch):
    rows, _ = chain
    seen = []
    rpc = mainnet.rpc

    def record(url, method, *args):
        if method == "eth_getProof":
            seen.append(args)
        return rpc(url, method, *args)

    monkeypatch.setattr(mainnet, "rpc", record)
    monkeypatch.setattr(fork, "rpc", record)
    for _ in range(2):
        saved = []
        status, data = web.read_account(ADDRESS, build=True, save=saved.append)
        assert status == 200
        assert sorted(a for a, _, _ in seen) == sorted(rows)
        assert all(
            tag == {"blockHash": data["hash"], "requireCanonical": True} for _, _, tag in seen
        )
        assert data["sandbox"]["proofStats"]["requests"] == 3
        assert data["sandbox"]["proofStats"]["reused"] == 1
        assert saved[0]["proofStats"] == data["sandbox"]["proofStats"]
        seen.clear()


def test_wallet_proof_transient_retry_is_bound_to_original_block(chain, monkeypatch):
    import time
    from urllib.error import HTTPError

    calls = []
    original = mainnet.rpc

    def rpc(url, method, *args):
        if method == "eth_getProof" and args[0] == ADDRESS:
            calls.append(args)
            if len(calls) == 1:
                raise mainnet.RPCFailure("eth_getProof: HTTP 503") from HTTPError(
                    url, 503, "", {}, None
                )
        return original(url, method, *args)

    monkeypatch.setattr(mainnet, "rpc", rpc)
    monkeypatch.setattr(fork, "rpc", rpc)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    status, data = web.read_account(ADDRESS, build=True)
    assert status == 200, data
    assert len(calls) == 2 and calls[0] == calls[1]
    assert data["sandbox"]["proofRetries"] == [{"address": ADDRESS, "http": 503}]


def test_reused_proof_still_checks_changed_state(chain, monkeypatch):
    hydrate = fork.hydrate

    def changed(url, payload, *args, **kwargs):
        hydrate(url, payload, *args, **kwargs)
        payload["alloc"][ADDRESS]["nonce"] = "0x9"

    monkeypatch.setattr(fork, "hydrate", changed)
    saved = []
    status, data = web.read_account(ADDRESS, build=True, save=saved.append)
    assert status == 502 and not saved and "依赖" in data["error"]


def test_capture_does_not_return_different_address(chain, monkeypatch):
    rows, plan = chain
    monkeypatch.setattr(mainnet, "capture", lambda *_: rows[plan[0]["to"]])
    assert web.read_account(ADDRESS)[0] == 502


def test_missing_address_cannot_be_substituted_by_valid_snapshot(chain, monkeypatch):
    rows, _ = chain
    monkeypatch.setattr(mainnet, "capture", lambda *_: rows[ADDRESS])
    status, data = web.read_account("0x" + "cd" * 20, build=True)
    assert status == 502 and "sandbox" not in data


def test_proof_plan_reports_progress_without_crossing_accounts(chain):
    events = []
    status, data = web.read_account(ADDRESS, build=True, progress=events.append)
    assert status == 200, data
    assert any("证明" in s and "2/3" in s for s in events)
    assert "重放" in events[-1]
    # Balance, classification and block should be visible while asset discovery is pending.
    assert any(
        f"#{data['block']}" in s
        and data["kind"] in s
        and f"{data['eth']} ETH" in s
        and "补齐" in s
        for s in events
    )
    assert all("0x" not in s for s in events)


@pytest.mark.parametrize("chain", [{"balance": 125_000_000_000_000}], indirect=True)
def test_limited_balance_runs_both_full_probes_from_one_sandbox(chain):
    from guixu import conditional

    saved = []
    assert web.read_account(ADDRESS, build=True, save=saved.append)[0] == 200
    result = conditional.run(saved[0])
    assert result["initial"]["balance_wei"] == 125_000_000_000_000
    assert "minimum_probe" not in result
    for key, amount in [("small_probe", 10**13), ("native_probe", 10**16)]:
        probe = result[key]
        assert probe["status"] == "SUCCESS"
        assert probe["before"] == result["migration"]["after"]
        assert probe["receiver_delta_wei"] == amount
        assert probe["before"]["balance_wei"] - probe["after"]["balance_wei"] == (
            amount + probe["fee_wei"]
        )
    assert result["proofStats"]["requests"] == 3


def test_two_distinct_transient_errors_without_retrying_one_twice(chain, monkeypatch):
    import time
    from urllib.error import HTTPError

    seen = []
    rpc = mainnet.rpc

    def fail_once(url, method, *args):
        if method == "eth_getProof":
            assert url == "https://eth.drpc.org"
            addr = args[0]
            seen.append(addr)
            if seen.count(addr) == 1 and addr in (ADDRESS, chain[1][0]["to"]):
                raise mainnet.RPCFailure("eth_getProof: HTTP 500") from HTTPError(
                    url, 500, "", {}, None
                )
        return rpc(url, method, *args)

    monkeypatch.setattr(mainnet, "rpc", fail_once)
    monkeypatch.setattr(fork, "rpc", fail_once)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    saved = []
    status, data = web.read_account(ADDRESS, build=True, save=saved.append, provider="drpc")
    assert status == 200, data
    assert data["provider"] == saved[0]["provider"] == "dRPC"
    assert "dRPC" in str(data["review"]) and "PublicNode" not in str(data["review"])
    assert [s["address"] for s in data["sandbox"]["proofRetries"]] == [
        ADDRESS,
        chain[1][0]["to"],
    ]
    assert len(seen) == 5


def test_profile_retained_in_frozen_snapshot_and_review(chain):
    saved = []
    code, report = web.read_account(ADDRESS, build=True, save=saved.append)
    assert code == 200 and "readProfile" in report
    profile = report["readProfile"]
    assert profile == saved[0]["readProfile"]
    assert list(profile["stages"]) == ["account", "hydrate", "proofs", "replay"]
    times = {k: v["elapsedMs"] for k, v in profile["stages"].items() if k != "account"}
    assert times[profile["slowestStage"]] == max(times.values()) > 0
    assert "只读耗时" in str(report["review"]["groups"]["快照与证明"])
    assert all(not row["failed"] for row in profile["stages"].values())
