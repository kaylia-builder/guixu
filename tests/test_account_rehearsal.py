"""Public account migration needs one proof and no asset or authorization calls."""

import json
import secrets
import time
from copy import deepcopy
from functools import cache

import pytest
import rlp
from test_snapshot import ADDRESS, TOKEN, make_bundle, proof_nodes
from test_web import request, server  # noqa: F401
from trie import HexaryTrie

from guixu import fork, mainnet, rehearsal, runtime, samples, sandbox, web
from guixu.protocol import digest, qty, raw

LIVE = "/api/rehearsal"
DEMO = "/api/demo"
CONSENT = {"X-Assume-Authorization": "yes", "X-Guixu-Consent": "rpc"}
SAMPLE = "0xdb52809d12f9200f767dcc77520e04190bfa68b5"
HASH = "0x4a2dfcafc619572a4ed794a7ae21dc297200d44326efb931d40b09ee96adffb7"


def archive(key="usdc"):
    height, file, _ = samples.SAMPLES[key]
    return json.loads((samples.ROOT / str(height) / f"{file}.json").read_text())["snapshots"][0]


def replace_account(wallet, *, absent=False):
    """Rebuild a synthetic state and header for an otherwise ordinary RPC response."""
    head, proof = wallet["header"], wallet["proof"]
    trie = HexaryTrie({})
    if not absent:
        code_hash = digest(raw(wallet["code"]))
        proof["codeHash"] = "0x" + code_hash.hex()
        trie[digest(raw(wallet["address"]))] = rlp.encode(
            [qty(wallet["nonce"]), qty(wallet["balance"]), raw(proof["storageHash"]), code_hash]
        )
    head["stateRoot"] = "0x" + trie.root_hash.hex()
    header = [(qty if k in mainnet.QUANTITIES else raw)(head[k]) for k in mainnet.HEADER]
    head["hash"] = "0x" + digest(rlp.encode(header)).hex()
    proof["accountProof"] = proof_nodes(trie, wallet["address"])
    mainnet.verify_header(head)


def at_node(monkeypatch, wallet):
    """Only implement six read methods, pinned to one canonical block."""
    queries = []

    def read(url, method, *args):
        queries.append(method)
        assert url == "https://eth.drpc.org"
        if method == "eth_chainId":
            return "0x1"
        if method == "eth_getBlockByNumber":
            assert args == ("finalized", False)
            return wallet["header"]
        ref = {"blockHash": wallet["header"]["hash"], "requireCanonical": True}
        if method == "eth_getProof":
            assert args == (wallet["address"], [], ref)
            return wallet["proof"]
        assert args == (wallet["address"], ref)
        return wallet[
            {
                "eth_getBalance": "balance",
                "eth_getCode": "code",
                "eth_getTransactionCount": "nonce",
            }[method]
        ]

    monkeypatch.setattr(mainnet, "rpc", read)
    monkeypatch.setattr(fork, "rpc", lambda *a: pytest.fail("asset reads disabled"))
    monkeypatch.setattr(fork, "default_plan", lambda *a: pytest.fail("no asset plan"))
    return queries


def with_address(addr):
    return {**CONSENT, "X-Public-Address": addr, "X-Guixu-Provider": "drpc"}


def lookup(addr, stages=None):
    code, data, saved = web.evaluate(
        LIVE, with_address(addr), (stages if stages is not None else []).append
    )
    assert code == 200, data
    assert saved is None
    assert data["address"] == addr.lower()
    return data


def test_notion_example_uses_original_balance_and_one_proven_account(monkeypatch, pinned_eels):
    wallet = archive()
    wallet["proof"]["unrelated"] = "provider-only metadata"
    before = deepcopy(wallet)
    calls = at_node(monkeypatch, wallet)
    stages = []
    data = lookup("0x" + SAMPLE[2:].upper(), stages)
    assert wallet == before
    assert calls == [
        "eth_chainId",
        "eth_getBlockByNumber",
        "eth_getProof",
        "eth_getBalance",
        "eth_getTransactionCount",
        "eth_getCode",
    ]
    r = data["report"]
    assert (r["status"], r["title"]) == ("SUCCESS", "🟢 条件迁移成功")
    assert r["address"] == "0xdb52…68b5" and r["block"] == 26679832 and r["hash"] == HASH
    assert r["provider"] == "dRPC" and r["source"] == "MAINNET"
    assert r["sourceChain"] == 1 and r["executionChain"] == 31337
    assert r["proof"]["accounts"] == 1 and r["proof"]["slots"] == 0
    assert r["proof"]["localRoot"] != r["proof"]["mainnetRoot"]
    assert r["proof"]["mainnetRoot"] == wallet["header"]["stateRoot"]
    sections = r["sections"]
    assert [s["title"] for s in sections] == [
        "账户信息",
        "迁移前后对比",
        "迁移验证结果",
        "迁移费用",
        "风险与建议",
        "技术依据",
    ]
    assert [len(s["rows"]) for s in sections] == [6, 5, 8, 4, 6, 5]
    assert sections[1]["rows"][-1] == ["原生 ECDSA 权限", "启用", "模拟禁用"]
    checks = dict(sections[2]["rows"])
    assert checks["0.01 ETH 转账"] == "⚠️ 余额不足"
    assert checks["新密钥签名验证"] == checks["小额 ETH 转账"] == "✅ 通过"
    assert checks["迁移失败回滚"] == checks["补充测试资金后转账"] == "✅ 通过"
    assert sections[3]["rows"] == [
        ["钱包部署（参考）", "689,952", "0.00017367 ETH"],
        ["初始委托（参考）", "58,006", "0.00001460 ETH"],
        ["密钥切换与自检", "954,848", "0.00024035 ETH"],
        ["迁移后小额转账", "569,104", "0.00014325 ETH"],
    ]
    assert dict(sections[4]["rows"])["旧密钥真实失效"] == "尚未验证"
    assert list(dict(sections[5]["rows"])) == [
        "EIP-1186",
        "EIP-1898",
        "EIP-7702",
        "EIP-7851",
        "EIP-8141",
    ]
    original = data["raw"]["original"]
    funded = data["raw"]["funded"]
    assert int(original["migration"]["before"]["balance_wei"]) == 3949514659538565
    assert original["small_probe"]["before"] == original["native_probe"]["before"]
    assert original["native_probe"]["status"] == "INSUFFICIENT_TRANSFER_BALANCE"
    assert original["native_probe"]["receiver_delta_wei"] == "0"
    assert funded["native_probe"]["receiver_delta_wei"] == "10000000000000000"
    assert funded["migration"]["before"]["code"] == original["migration"]["before"]["code"]
    assert funded["migration"]["before"]["nonce"] == original["migration"]["before"]["nonce"]
    # The temporary key changes calldata pricing. Check the actual reserve for
    # this transaction plan, including the larger of the two independent probes.
    added = int(data["raw"]["added_wei"])
    reserved = (
        int(original["migration"]["gas_budget_wei"])
        + int(original["native_probe"]["gas_budget_wei"])
        + 10**16
    )
    assert added > 0 and 3949514659538565 + added == reserved
    assert int(funded["migration"]["before"]["balance_wei"]) == reserved
    assert mainnet.verified_alloc(data["raw"]["snapshot"], HASH)[SAMPLE]["code"] == "0x"
    assert "provider-only metadata" not in json.dumps(data)
    assert [frame["status"] for frame in r["original"]["rollback"]["frames"]] == ["0x1"] * 4 + [
        "0x0"
    ]
    assert r["original"]["rollback"]["restored"] is True
    assert r["original"]["rollback"]["frames"][-1]["gasUsed"] == 1
    assert r["original"]["native_probe"]["received_wei"] == "0"
    assert r["funded"]["native_probe"]["received_wei"] == "10000000000000000"
    serialized = json.dumps([r, stages])
    for private in (
        SAMPLE,
        "3949514659538565",
        str(added),
        str(reserved),
        "added_wei",
        "balance_wei",
        "accountProof",
        "inventory",
        "USDC",
    ):
        assert private not in serialized
    assert not any(
        x in json.dumps(data)
        for x in ("secretKey", "secret_key", "privateKey", "seed", "0xa0b86991")
    )


@pytest.mark.parametrize("key,expected", [("core", False), ("erc1155", True)])
def test_funding_only_for_actual_shortfall(key, expected, monkeypatch, pinned_eels):
    wallet = archive(key)
    at_node(monkeypatch, wallet)
    data = lookup(wallet["address"])
    r = data["report"]
    assert r["status"] == "SUCCESS"
    assert bool(r["funded"]) is expected
    assert bool(int(data["raw"]["added_wei"])) is expected
    assert (r["original"]["native_probe"]["status"] == "SUCCESS") is not expected
    if not expected:
        assert "无需" in dict(r["sections"][2]["rows"])["补充测试资金后转账"]


@pytest.fixture(scope="module")
def balance_reports(tmp_path_factory, pinned_eels):
    # Fix the experimental key and transactions. Only the starting balance varies.
    reports = {}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rehearsal, "prepare", cache(rehearsal.prepare))
        for micro_eth in (0, 80, 100, 10_000, 10_060, 10_120):
            path = tmp_path_factory.mktemp("balances")
            make_bundle(path, balance=micro_eth * 10**12)
            wallet = json.loads((path / "wallet.json").read_text())
            at_node(patch, wallet)
            reports[micro_eth] = lookup(ADDRESS)["report"]
    return reports


def test_more_funds_cannot_downgrade_the_same_rehearsal(balance_reports):
    assert [r["status"] for r in balance_reports.values()] == [
        "FAILED",
        "FAILED",
        "LIMITED",
        "SUCCESS",
        "SUCCESS",
        "SUCCESS",
    ]
    for amount in (0, 80, 100):
        r = balance_reports[amount]
        assert r["funded"]["small_probe"]["status"] == "SUCCESS"
        assert "手续费" in r["conclusion"]
        if amount == 100:
            assert r["title"] == "🟡 迁移成功，部分功能受限"
            assert r["original"]["migration"]["status"] == "SUCCESS"
            assert r["original"]["small_probe"]["status"] == "REJECTED"
        else:
            assert r["title"] == "🔴 迁移模拟失败"
            assert r["original"]["migration"]["status"] == "REJECTED"
            assert "✅ 通过" not in dict(r["sections"][2]["rows"])["抗量子密钥切换"]
            assert "足以支付" not in str(r["sections"][3])
    for amount, reason in (
        (10_000, "INSUFFICIENT_TRANSFER_BALANCE"),
        (10_060, "INSUFFICIENT_AFTER_GAS_RESERVATION"),
    ):
        r = balance_reports[amount]
        assert r["original"]["native_probe"]["status"] == reason
        assert r["original"]["native_probe"]["received_wei"] == "0"
        assert r["funded"]["native_probe"]["received_wei"] == "10000000000000000"
    direct = balance_reports[10_120]
    assert direct["original"]["native_probe"]["received_wei"] == "10000000000000000"
    assert not direct["funded"]


def test_summary_identifies_which_transfers_needed_funding(balance_reports):
    for amount, reason in ((10_000, "本金不足"), (10_060, "预留手续费后余额不足")):
        report = balance_reports[amount]
        summary = report["conclusion"]
        assert "旧密钥已授权" in summary and "实验钱包" in summary
        assert "原余额" in summary and "0.00001 ETH" in summary
        assert "0.01 ETH" in summary and reason in summary
        assert "仅在" in summary and "独立副本" in summary
        assert "真实钱包授权" in report["notice"] and "应用兼容性" in report["notice"]
    direct = balance_reports[10_120]["conclusion"]
    assert "原余额" in direct and "分别到账" in direct and "补充" not in direct


def test_switch_self_check_does_not_imply_transfer_signature_or_full_reversal(balance_reports):
    r = balance_reports[100]
    assert "切换时自检通过" in r["sections"][1]["rows"][3][2]
    checks = dict(r["sections"][2]["rows"])
    assert checks["新密钥签名验证"] == "未确认"
    assert checks["补充测试资金后转账"] == "✅ 通过"
    assert "未进入" in r["conclusion"] and "签名验证" in r["conclusion"]
    for amount in (100, 10_000, 10_060, 10_120):
        notes = "".join(balance_reports[amount]["sections"][2]["notes"])
        assert "已委托" in notes and "手续费" in notes and "交易序号" in notes
        assert "独立" in notes and "连续" in notes
    assert "已委托" not in str(balance_reports[0]["sections"][2]["notes"])


@pytest.mark.parametrize("limit", ["self_check_gas", "migration_gas_limit"])
def test_actual_frame_failure_is_red_while_expected_rollback_is_not(
    limit, monkeypatch, pinned_eels
):
    wallet = archive()
    at_node(monkeypatch, wallet)
    prepare = rehearsal.prepare
    monkeypatch.setattr(rehearsal, "prepare", lambda *a, **kw: prepare(*a, **{limit: 1}, **kw))
    r = lookup(SAMPLE)["report"]
    assert r["status"] == "FAILED"
    assert r["original"]["migration"]["status"] == "FRAME_GAS_LIMIT_REACHED"
    frames = r["original"]["migration"]["frames"]
    assert frames[-1]["status"] == ("0x2" if limit == "migration_gas_limit" else "0x0")
    assert not r["funded"]
    assert "模拟禁用" not in str(r["sections"][1])
    assert "新密钥可以正常" not in r["conclusion"]


@pytest.mark.parametrize(
    "fault", ["proof", "block", "import", "contract", "rpc", "absent", "engine"]
)
def test_unknown_is_never_a_verified_failure_or_success(
    fault, tmp_path, monkeypatch, pinned_eels
):
    wallet = archive()
    if fault == "contract":
        make_bundle(tmp_path)
        wallet = json.loads((tmp_path / "contracts" / f"{TOKEN}.json").read_text())
        wallet["proof"]["storageProof"] = []
    if fault == "proof":
        wallet["proof"]["balance"] = "0x1"
    if fault == "block":
        wallet["header"]["number"] = "0x1"
    if fault == "import":
        original = sandbox.import_alloc

        def changed(*args):
            out = original(*args)
            out["alloc"][SAMPLE]["balance"] = "0x01"
            return out

        monkeypatch.setattr(sandbox, "import_alloc", changed)
    at_node(monkeypatch, wallet)
    if fault == "rpc":

        def offline(*a):
            raise mainnet.RPCFailure("private endpoint diagnostic")

        monkeypatch.setattr(mainnet, "rpc", offline)
    if fault == "absent":
        replace_account(wallet, absent=True)
    if fault == "engine":
        monkeypatch.setattr(web, "local_executor", lambda: False)
        monkeypatch.setattr(
            mainnet, "rpc", lambda *_: pytest.fail("no RPC when engine unavailable")
        )
    monkeypatch.setattr(rehearsal, "prepare", lambda *_a, **_kw: pytest.fail("must stop"))
    data = lookup(wallet["address"])
    r = data["report"]
    assert (r["status"], r["title"]) == ("UNKNOWN", "⚪ 当前无法判断或暂不支持")
    assert len(r["sections"]) == 6 and not r["original"] and not r["funded"]
    assert "未执行" in str(r["sections"][2])
    assert "模拟禁用" not in str(r) and "✅ 通过" not in str(r["sections"][2])
    assert "private endpoint" not in str(data) and not data.get("raw")
    if fault == "contract":
        assert "合约账户" in str(r["sections"][0]) and r["block"] == 26667143
    elif fault == "absent":
        assert "未找到" in r["conclusion"]


@pytest.mark.parametrize("code", ["0xef0100" + "ab" * 20, "0xef0101" + "cd" * 20, "0x"])
def test_delegated_or_unproven_storage_stops_before_execution(code, monkeypatch):
    wallet = archive()
    wallet["code"] = code
    if code == "0x":
        slots = HexaryTrie({})
        slots[digest(raw(mainnet.word("1")))] = rlp.encode(7)
        wallet["proof"]["storageHash"] = "0x" + slots.root_hash.hex()
    replace_account(wallet)
    at_node(monkeypatch, wallet)
    monkeypatch.setattr(web, "local_executor", lambda: True)
    monkeypatch.setattr(
        sandbox, "import_alloc", lambda *_: pytest.fail("must not assume empty storage")
    )
    r = lookup(SAMPLE)["report"]
    assert r["status"] == "UNKNOWN" and not r["eligible"]
    assert r["kind"] == ("含存储的无代码账户" if code == "0x" else "委托账户")
    assert r["proof"]["storageRoot"] == wallet["proof"]["storageHash"]
    assert not r["proof"]["localRoot"] and not r["original"] and not r["funded"]
    assert "模拟禁用" not in str(r)


def test_no_rpc_example_is_pinned_and_explicit(monkeypatch, pinned_eels):
    monkeypatch.setattr(mainnet, "rpc", lambda *_: pytest.fail("offline means offline"))
    code, data, saved = web.evaluate(DEMO, {"X-Assume-Authorization": "yes"}, lambda _: None)
    assert code == 200 and saved is None
    assert data["address"] == SAMPLE
    r = data["report"]
    assert r["source"] == "PUBLIC_ARCHIVE" and r["hash"] == HASH and r["status"] == "SUCCESS"
    assert r["original"]["native_probe"]["status"] == "INSUFFICIENT_TRANSFER_BALANCE"


def test_invalid_or_unconsented_requests_stop_before_reading(monkeypatch):
    monkeypatch.setattr(mainnet, "rpc", lambda *_: pytest.fail("no consent"))
    app = web.Service()
    for change in [
        {"X-Guixu-Consent": ""},
        {"X-Assume-Authorization": ""},
        {"X-Public-Address": "0xBAD"},
        {"X-Guixu-Sample": "usdc"},
        {"X-Guixu-Assets": "extended"},
        {"X-Guixu-Provider": "elsewhere"},
    ]:
        code, _ = app.check("tab", LIVE, with_address(SAMPLE) | change)
        assert code == 400
    assert app.check("tab", DEMO, {})[0] == 400
    assert app.check("tab", DEMO, with_address(SAMPLE))[0] == 400
    assert web.Service(scope="invited").check("tab", LIVE, with_address(SAMPLE))[0] == 403


def test_local_async_result_survives_refresh_and_separates_evidence(
    server,  # noqa: F811
    monkeypatch,
    pinned_eels,
):
    user, other = secrets.token_hex(32), secrets.token_hex(32)
    check = {"X-Guixu-Check": secrets.token_hex(16)}
    headers = with_address(SAMPLE) | check
    calls = at_node(monkeypatch, archive())
    assert request(server, user, LIVE, "POST", **headers)[0] == 202
    assert request(server, user, LIVE, "POST", **headers)[0] == 409
    assert request(server, other, "/api/outcome", **check)[0] == 404
    for _ in range(600):
        code, body = request(server, user, "/api/outcome", **check)
        if code != 202:
            break
        time.sleep(0.1)
    assert code == 200 and json.loads(body)["report"]["status"] == "SUCCESS"
    assert "raw" not in json.loads(body) and b"3949514659538565" not in body
    assert request(server, user, "/api/outcome", **check)[1] == body
    assert request(server, other, "/api/evidence", **check)[0] == 404
    proof = json.loads(request(server, user, "/api/evidence", **check)[1])
    assert (
        proof["snapshot"]["address"] == SAMPLE and proof["snapshot"]["header"]["hash"] == HASH
    )
    assert proof["original"]["migration"]["status"] == "SUCCESS"
    assert len(calls) == 6
    assert not server.snapshots
    assert request(server, user, "/api/clear", "POST")[0] == 200
    for path in ("/api/outcome", "/api/evidence"):
        assert request(server, user, path, **check)[0] == 404


@pytest.mark.parametrize("stage", ["rollback", "native_probe", "funded"])
def test_interruptions_retain_only_checked_steps(stage, monkeypatch, pinned_eels):
    at_node(monkeypatch, archive())
    execute = rehearsal.execute_step

    def interrupted(head, state, plan, address, name):
        if (
            stage == "funded"
            and name == "migration"
            and int(state[address]["balance"], 16) > 10**16
        ):
            raise ValueError("incomplete control")
        output, step = execute(head, state, plan, address, name)
        if stage == "native_probe" and name == stage:
            step["receipt"]["frameReceipts"][0].pop("stateGasUsed")
        return output, step

    def no_rollback(*args):
        raise ValueError("could not verify rollback")

    monkeypatch.setattr(rehearsal, "execute_step", interrupted)
    if stage == "rollback":
        monkeypatch.setattr(rehearsal, "rollback_control", no_rollback)
    data = lookup(SAMPLE)
    r = data["report"]
    checks = dict(r["sections"][2]["rows"])
    assert r["status"] == ("LIMITED" if stage == "funded" else "UNKNOWN")
    assert r["original"]["migration"]["status"] == "SUCCESS"
    assert checks["抗量子密钥切换"] == "✅ 通过"
    assert not r["funded"] and not data["raw"]["funded"]
    assert data["raw"]["original"].keys() == r["original"].keys()
    if stage == "rollback":
        assert checks["迁移失败回滚"] == "未确认" and checks["小额 ETH 转账"] == "未执行"
        assert "已验证权限和存储回滚" not in str(r)
    else:
        assert checks["迁移失败回滚"] == checks["小额 ETH 转账"] == "✅ 通过"
        if stage == "native_probe":
            assert checks["0.01 ETH 转账"] == "未确认" and "native_probe" not in r["original"]
        else:
            assert checks["0.01 ETH 转账"] == "⚠️ 余额不足"
            assert checks["补充测试资金后转账"] == "未确认"


@pytest.mark.parametrize("path", [LIVE, DEMO])
@pytest.mark.parametrize("issue", ["deadline", "broken", "limit", "invalid"])
def test_worker_failure_delivers_unknown_without_losing_error_metrics(path, issue):
    def evaluate(*_args):
        if issue == "deadline":
            raise runtime.Limit(504, "private diagnostic")
        if issue == "broken":
            raise OSError("internal error")
        return (503 if issue == "limit" else 422), {"error": "private diagnostic"}, None

    service = web.Service(scope="preview", evaluator=evaluate)
    code, data = service.check("tab", path, with_address(SAMPLE) if path == LIVE else CONSENT)
    assert code == 200 and "raw" not in data and "error" not in data
    assert data["executionHost"] == "LOCAL_PREVIEW"
    r = data["report"]
    assert r["status"] == "UNKNOWN" and len(r["sections"]) == 6
    assert not r["original"] and not r["funded"] and not r["proof"]
    assert r["source"] == ("MAINNET" if path == LIVE else "PUBLIC_ARCHIVE")
    assert dict(r["sections"][2]["rows"])["抗量子密钥切换"] == "未确认"
    assert "private diagnostic" not in str(data) and "internal error" not in str(data)
    metrics = service.stats.snapshot()[path[5:]]
    assert metrics["ok"] == 0
    assert metrics["timeout" if issue == "deadline" else "errors"] == 1


def test_newest_report_only_and_expiration_cover_evidence():
    def evaluate(*_):
        return 200, {"report": {"status": "SUCCESS"}, "raw": {"original": {}}}, None

    app = web.Service(evaluator=evaluate)
    previous = None
    for _ in range(2):
        check = secrets.token_hex(16)
        headers = {**CONSENT, "X-Guixu-Check": check}
        assert app.check("tab", DEMO, headers, background=True)[0] == 202
        for _ in range(100):
            if app.outcome("tab", check)[0] != 202:
                break
            time.sleep(0.01)
        assert app.outcome("tab", check, evidence=True)[0] == 200
        if previous:
            for evidence in (False, True):
                assert app.outcome("tab", previous, evidence=evidence)[0] == 404
        previous = check
    key = ("tab", check)
    deadline, value = app.outcomes[key]
    assert 295 < deadline - time.monotonic() <= 300
    app.outcomes[key] = (time.monotonic() - 1, value)
    for evidence in (False, True):
        assert app.outcome("tab", check, evidence=evidence)[0] == 404
    assert not app.outcomes
