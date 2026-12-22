"""The printed decision must agree with the underlying experiment."""

import pytest


@pytest.mark.parametrize(
    "wei, expected",
    [(1, "0.000000000000000001"), (10**19, "10"), (9989999999998567800, "9.9899999999985678")],
)
def test_wei_precision(wei, expected):
    from guixu import reports

    assert reports.eth(wei) == expected


def test_snapshot_failure_is_visible_even_when_migration_succeeded(tmp_path):
    from guixu import reports

    data = {
        "address": "0x" + "aa" * 20,
        "block": 26667367,
        "chainId": 1,
        "local_recipient": "0x" + "bb" * 20,
        "initial": {"balance_wei": 10**14},
        "engine": "EELS Bogota",
        "revision": "0123456789",
        "base_fee_per_gas_wei": 7,
        "migration": {
            "status": "SUCCESS",
            "fee_wei": 42,
            "gas_used": 6,
            "after": {"balance_wei": 10**14 - 42},
        },
        "native_probe": {
            "status": "INSUFFICIENT_TRANSFER_BALANCE",
            "amount_wei": 10**16,
            "fee_wei": 35,
            "gas_used": 5,
            "receiver_delta_wei": 0,
        },
        "small_probe": {
            "status": "REJECTED",
            "amount_wei": 10**13,
            "fee_wei": 0,
            "gas_used": 0,
            "receiver_delta_wei": 0,
        },
        "post_migration_views": {
            "matched": 0,
            "mismatched": 1,
            "unverified": 0,
            "checks": [{"label": "<script>bad()</script>", "status": "MISMATCH"}],
        },
    }
    assert not reports.snapshot_passed(data)
    reports.write_snapshot(tmp_path, data)
    page = (tmp_path / "report.html").read_text()
    assert "未通过" in page and "拒绝" in page and "不一致" in page
    assert "<script>" not in page and "&lt;script&gt;" in page
    data["small_probe"]["status"] = "SUCCESS"
    assert not reports.snapshot_passed(data)
    data.update(
        migration={
            "status": "FRAME_FAILED",
            "fee_wei": 7,
            "gas_used": 1,
            "after": {"balance_wei": 10**14 - 7},
        },
        small_probe={"status": "NOT_RUN"},
        native_probe={"status": "NOT_RUN"},
        post_migration_views=None,
    )
    assert not reports.snapshot_passed(data)
    reports.write_snapshot(tmp_path, data)
    page = (tmp_path / "report.html").read_text()
    assert "未执行" in page and "未通过" in page
