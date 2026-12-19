"""Balance read compatibility is distinct from byte-for-byte replay."""

import pytest

from guixu.balances import is_balance_call, missing_balance_branch
from guixu.mainnet import word
from guixu.portfolio import compare_view

CALL = "0x70a08231" + "00" * 12 + "ab" * 20
# Nonpayable Solidity dispatcher with a single decimals() selector.
ENTRY = "608060405234801561001057600080fd5b506004361061002b5760003560e01c"
DECIMALS = "8063313ce5671461003057"
REJECT = "5b600080fd"
CODE = "0x" + ENTRY + DECIMALS + REJECT + "5b00"


def compare(value, error=None, code=CODE, data=CALL):
    view = {
        "to": "0x" + "11" * 20,
        "data": data,
        "label": "arbitrary label",
        "value": value,
        "expected_revert": error == "Revert",
    }
    return compare_view(view, {"value": value, "error": error}, code)


def test_dispatch_rejects_balance_of():
    row = compare("0x", "Revert")
    assert row["status"] == "UNVERIFIED_REVERT"
    assert row["balance_check"] == {"reason": "NONSTANDARD_NO_BALANCE_OF", "balance_raw": None}
    # Unreachable selector bytes must not affect recognition.
    assert missing_balance_branch(bytes.fromhex(CODE[2:] + "6370a08231"))


def test_binary_dispatch():
    # A selector below the pivot takes the jump to byte 0x30.
    code = ENTRY + "8063800000001161003057" + "600080fd00" + "5b" + DECIMALS + REJECT
    assert missing_balance_branch(bytes.fromhex(code))
    assert not missing_balance_branch(bytes.fromhex(code.replace("313ce567", "70a08231")))
    assert not missing_balance_branch(bytes.fromhex(code.replace("80000000", "31000000")))


@pytest.mark.parametrize(
    "code",
    [
        None,
        "0x",
        "0x363d3d373d3d3d363d73" + "11" * 20 + "5af43d82803e903d91602b57fd5bf3",
        CODE.replace("313ce567", "70a08231"),
        CODE[:64],
        "0x" + ENTRY + DECIMALS + "5b5af400",
    ],
)
def test_revert_alone_does_not_mean_missing_selector(code):
    row = compare("0x", "Revert", code)
    assert row["balance_check"] == {"reason": "CALL_REVERTED", "balance_raw": None}


def test_revert_reason_distinct_from_dispatch_reject():
    assert compare("0x12345678", "Revert")["balance_check"]["reason"] == "CALL_REVERTED"


@pytest.mark.parametrize(
    ("value", "status", "reason"),
    [
        ("0x", "UNVERIFIED_EMPTY", "EMPTY_RETURN"),
        ("0x00", "UNVERIFIED_FORMAT", "NONSTANDARD_RETURN_LENGTH"),
        ("0x" + "00" * 64, "UNVERIFIED_FORMAT", "NONSTANDARD_RETURN_LENGTH"),
    ],
)
def test_bad_return_never_a_balance(value, status, reason):
    row = compare(value)
    assert row["status"] == status
    assert row["balance_check"] == {"reason": reason, "balance_raw": None}


@pytest.mark.parametrize("amount", [0, 2**256 - 1])
def test_uint256_from_proxy_or_nft_not_erc20_certification(amount):
    row = compare(word(str(amount)), code=None)
    assert row["status"] == "MATCH"
    assert row["balance_check"] == {"reason": "UINT256_RETURNED", "balance_raw": str(amount)}


def test_other_methods_and_mismatch():
    for data in (
        CALL[:10],
        CALL + "00",
        CALL.replace("70a08231", "6352211e"),
        "0x70a08231" + "ff" * 32,
    ):
        assert not is_balance_call(data)
        assert "balance_check" not in compare("0x", "Revert", data=data)
    assert "balance_check" not in compare("0x", "OutOfGasError")
