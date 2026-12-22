import pytest

from guixu import statement


@pytest.mark.parametrize("available,gap", [(0, 13), (12, 1), (13, 0), (14, 0)])
def test_budget(available, gap):
    op = {
        "gas_budget_wei": 10,
        "amount_wei": 3,
        "before": {"balance_wei": available},
        "fee_wei": 0,
        "receipt": None,
        "status": "REJECTED",
    }
    item = statement.cost(op)
    assert item["shortfallWei"] == str(gap)
    assert item["chargedWei"] == "0" and item["status"] == "REJECTED"
    assert statement.cost({"status": "NOT_RUN"})["chargedWei"] is None


def test_unknown_fee():
    assert (
        statement.cost({"receipt": None, "mode": "LOCAL_CALLER_ASSUMPTION"})["chargedWei"]
        is None
    )


def test_preserve_quantities():
    data = statement.exact({"a": [{"fee_wei": 2**80, "nonce": 2**56, "status": "REJECTED"}]})
    assert data["a"][0] == {"fee_wei": str(2**80), "nonce": str(2**56), "status": "REJECTED"}


def record(*, balance=10**18, price=100):
    addr = "0x" + "aa" * 20
    return {
        "address": addr,
        "provider": "dRPC",
        "source": "MAINNET",
        "block": 220,
        "code": "0x",
        "hash": "0x" + "01" * 32,
        "mainnetRoot": "0x" + "02" * 32,
        "localRoot": "0x" + "03" * 32,
        "base_fee_wei": str(price),
        "proofScope": {addr: []},
        "initial": {"balance_wei": balance, "nonce": 4, "code": "0x"},
    }


def test_readonly_fee_reference_is_explicit_and_never_charged():
    info = statement.review(record(balance=0, price=11))
    assert info["version"] == 2 and info["overview"]["mode"] == "READ_ONLY"
    assert info["reference"]["chain"] == 31337
    for key, gas in {
        "deployment": 689952,
        "delegation": 58006,
        "migration": 965216,
        "followup": 385568,
    }.items():
        fee = info["fees"][key]
        assert fee["chargedWei"] is None and fee["status"] == "REFERENCE"
        assert fee["estimatedWei"] == fee["estimatedShortfallWei"] == str(gas * 11)
        assert fee["referenceGas"] == gas
    assert "参考" in str(info["groups"]["费用与准备"])
    assert any(r["code"] == "NO_ETH" for r in info["risks"])


def test_reference_uses_the_first_hypothetical_charge_for_the_next_stage():
    info = statement.review(record(balance=689952 + 58006 - 1, price=1))
    assert info["fees"]["deployment"]["estimatedShortfallWei"] == "0"
    assert info["fees"]["delegation"]["estimatedShortfallWei"] == "1"
    assert info["reference"]["setupWei"] == str(689952 + 58006)


def test_amounts_never_round_or_infer_unknown_decimals():
    assert statement.units("1000000000000000001", 18) == "1.000000000000000001"
    assert statement.units("12", 6) == "0.000012"
    assert statement.units(str(2**256 - 1), 0) == str(2**256 - 1)
    assert statement.units("10", None) == "10 最小单位"
    assert statement.units("1", 255) == "0." + "0" * 254 + "1"
    assert statement.units("100", 256) == "100 最小单位"


def test_grant_only_does_not_infer_a_token_or_a_balance():
    r = record()
    operator = "0x" + "22" * 20
    unit = {
        "standard": "ERC-1155",
        "contract": "0x" + "34" * 20,
        "tokenId": None,
        "symbol": "ERC-1155",
        "permission": "all",
        "operator": operator,
    }
    r["inventory"] = {
        "status": "ARCHIVE",
        "verified": [{"item": unit, "before": {"operator": "1"}}],
        "unknown": [],
    }
    r["source"] = "PUBLIC_ARCHIVE"
    info = statement.review(r)
    asset = info["positions"][0]
    assert asset["operator"] == operator and asset["balance"] == "持仓未知"
    assert asset["transfer"] == "未执行" and "全系列" in asset["permission"]
    assert "转移" in str(info["groups"][asset["group"]])
    assert "离线" in str(info["groups"]["快照与证明"])
    assert "不支持全资产发现、ERC-1155" not in str(info)


def test_discovery_failure_and_truncation_are_visible_without_verified_assets():
    r = record()
    r["inventory"] = {
        "status": "SCOPED",
        "verified": [],
        "skipped": 11,
        "limit": 6,
        "screened": 16,
        "scan": {
            "status": "PARTIAL",
            "queries": 12,
            "failedQueries": 2,
            "dropped": 4,
            "firstBlock": 1,
            "lastBlock": 220,
            "contracts": [],
            "errors": ["eth_getLogs: HTTP 503"],
        },
        "unknown": [{"contract": "0x" + "ff" * 20, "reason": "读取失败"}],
    }
    info = statement.review(r)
    rows = str(info["groups"]["发现范围"])
    assert all(x in rows for x in ("220", "11", "12", "读取失败", "503", "未知"))
    assert any(x["code"] == "SCAN_GAPS" for x in info["risks"])
    assert not info["positions"]


def test_precise_units_for_proven_core_balances_and_no_token_name_guessing():
    r = record()

    def check(label, n):
        return {"label": label, "value": str(n), "contract": "0x" + "01" * 20}

    r["checks"] = [check("USDC decimals", 6), check("USDC", 123456789), check("WETH", 9999)]
    rows = statement.review(r)["groups"]["账户与资产"]
    assert "123.456789 USDC" in next(x for x in rows if x["label"] == "USDC")["text"]
    assert "最小单位" in next(x for x in rows if x["label"] == "WETH")["text"]


def test_unknown_issuer_or_missing_evidence_never_gets_a_denial_badge():
    assert (
        statement.operation_status("denied", {"error": "Revert", "status": "UNKNOWN"}) == "未知"
    )
    assert (
        statement.operation_status("denied", {"error": "Revert", "status": "EXPECTED_DENIAL"})
        == "按预期拒绝"
    )
    assert statement.operation_status("denied", {"status": "REMAINING_GRANT"}) == "仍有授权"
    assert statement.operation_status("direct", {"status": "REVERTED"}) == "失败"
    assert statement.operation_status("revoke", {"status": "INSUFFICIENT_GAS_FUNDS"}) == "失败"


def test_duplicate_weth_and_permit2_has_a_single_fee_and_authority_row():
    from guixu import assets

    r = record()
    before = {"sender": "12", "receiver": "0", "approval": "1", "decimals": "18"}
    item = {
        "standard": "ERC-20",
        "contract": assets.WETH,
        "tokenId": None,
        "operator": assets.PERMIT2,
        "permission": "allowance",
        "symbol": "WETH",
    }
    r["checks"] = [{"label": "WETH", "value": "12", "contract": assets.WETH}]
    r["inventory"] = {"status": "ARCHIVE", "verified": [{"item": item, "before": before}]}
    info = statement.review(r)
    assert len(info["positions"]) == 1 and info["overview"]["activeGrants"] == 1
    assert len([k for k in info["risks"] if k["code"] == "ACTIVE_GRANT"]) == 1


def test_reference_setup_is_not_deducted_from_the_migration_or_probe():
    r = record(balance=99, price=1)
    initial = dict(r["initial"], storage={})
    receipt = {
        "frameReceipts": [{"status": "0x1"}],
        "transactionHash": "0x" + "00" * 32,
        "cumulativeGasUsed": "0x5",
    }
    r["migration"] = {
        "status": "SUCCESS",
        "before": initial,
        "after": dict(initial, balance_wei=94, nonce=5),
        "gas_budget_wei": 80,
        "receipt": receipt,
        "fee_wei": 5,
    }
    r["small_probe"] = {
        "status": "INSUFFICIENT_AFTER_GAS_RESERVATION",
        "gas_budget_wei": 90,
        "before": r["migration"]["after"],
        "amount_wei": 10,
    }
    info = statement.review(r)
    assert info["fees"]["migration"]["shortfallWei"] == "0"
    assert info["fees"]["small_probe"]["shortfallWei"] == "6"
    assert info["fees"]["migration"]["chargedWei"] == "5"
    assert info["fees"]["deployment"]["chargedWei"] is None
    assert info["overview"]["failures"] == 1
    assert "失败" in info["title"]


def test_explicit_budget_for_insufficient_weth_funds():
    from guixu import assets

    r = record()
    r["checks"] = [{"label": "WETH", "value": "12", "contract": assets.WETH}]
    r["assets"] = {
        "WETH": {"status": "INSUFFICIENT_GAS_FUNDS", "gas_budget_wei": 50, "available_wei": 40}
    }
    info = statement.review(r)
    assert info["fees"]["asset.direct"]["shortfallWei"] == "10"
    assert info["positions"][0]["transfer"] == "失败"


def test_verified_permit2_grant_is_visible_even_without_extended_discovery():
    from guixu import assets
    from guixu.fork_plan import USDC

    r = record()
    r["checks"] = [
        {"label": k, "value": str(n), "contract": USDC[1]}
        for k, n in [("USDC decimals", 6), ("USDC", 0), ("USDC Permit2", 5_000_000)]
    ]
    info = statement.review(r)
    assert info["overview"]["activeGrants"] == 1
    position = info["positions"][0]
    assert position["operator"] == assets.PERMIT2 and position["permission"] == "额度 5 USDC"
    assert position["balance"] == "0 USDC" and position["transfer"] == "未执行"
    assert next(r for r in info["risks"] if r["code"] == "ACTIVE_GRANT")["status"] == "已验证"


def test_grant_labels_are_distinct_from_unknown_or_out_of_scope():
    r = record()
    r["source"] = "PUBLIC_ARCHIVE"
    r["sample"] = "usdc"
    info = statement.review(r)
    assert next(r for r in info["risks"] if r["code"] == "HISTORICAL")["status"] == "历史数据"
    assert info["overview"]["activeGrants"] == 0


def test_failures_describe_the_branch_shortfall_in_the_summary():
    r = record(balance=111)
    r["migration"] = {
        "status": "REJECTED",
        "gas_status": "INSUFFICIENT_GAS_FUNDS",
        "before": r["initial"],
        "gas_budget_wei": 1000,
        "fee_wei": 0,
        "receipt": None,
    }
    info = statement.review(r)
    risk = next(r for r in info["risks"] if r["code"] == "NATIVE_FAILURE")
    assert "889 wei" in risk["text"]
    assert info["fees"]["migration"]["chargedWei"] == "0"


@pytest.mark.parametrize("outcome", ["REVERTED", "RETURNED_FALSE"])
def test_failed_revocation_identifies_the_contract_and_remaining_allowance(outcome):
    from guixu import assets, token_ops

    r = record()
    contract = "0x" + "43" * 20
    unit = token_ops.asset("ERC-20", contract, None, assets.PERMIT2)
    before = {"sender": "5", "receiver": "0", "approval": str(2**256 - 1)}
    r["inventory"] = {"verified": [{"item": unit, "before": before}]}
    r["migration"] = {"status": "SUCCESS"}
    r["assetResults"] = [
        {
            "item": unit,
            "before": before,
            "afterMigration": before,
            "operations": {"revoke": {"status": outcome, "after": before}},
        }
    ]
    info = statement.review(r)
    position = info["positions"][0]
    assert "0x4343…4343" in position["group"]
    risk = next(row for row in info["risks"] if row["code"] == "ASSET_INCOMPLETE")
    assert risk["status"] == "失败" and contract in risk["text"]
    assert "授权仍有效" in risk["text"] and "撤销后" in risk["text"]
    assert info["overview"]["failures"] == 1
    assert str(2**256 - 1) not in risk["text"]
    assert str(2**256 - 1) in str(info["groups"][position["group"]])
