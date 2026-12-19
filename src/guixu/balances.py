"""Diagnose balanceOf(address) reads without inferring a token type or a zero."""

import re

from .protocol import digest, raw

SELECTOR = digest(b"balanceOf(address)")[:4]
# Only recognize a Solidity dispatcher starting at byte zero. Unknown code,
# including proxy fallbacks, cannot prove a missing method by a byte search.
ENTRY = re.compile(
    rb"\x60\x80\x60\x40\x52"
    rb"(?:\x34\x80\x15\x61(?:\x00\x10\x57\x60\x00|\x00\x0f\x57\x5f)\x80\xfd\x5b\x50)?"
    rb"\x60\x04\x36\x10(?:\x60.|\x61..)\x57(?:\x60\x00|\x5f)\x35\x60\xe0\x1c",
    re.DOTALL,
)
BRANCH = re.compile(rb"\x80\x63(.{4})(\x11|\x14)(\x60.|\x61..)\x57", re.DOTALL)
REJECT = re.compile(rb"(?:\x60\x00|\x5f)\x80\xfd")


def missing_balance_branch(code):
    """Follow only selector comparisons to an unconditional empty revert."""
    start = ENTRY.match(code)
    if not start:
        return False
    pos = start.end()
    comparisons = 0
    while pos < len(code):
        if code[pos] == 0x5B:  # JUMPDEST
            pos += 1
            continue
        branch = BRANCH.match(code, pos)
        if not branch:
            return comparisons > 0 and REJECT.match(code, pos) is not None
        key, op, jump = branch.groups()
        pos = branch.end()
        if op == b"\x14":  # EQ: an explicit handler may itself revert.
            if key == SELECTOR:
                return False
            comparisons += 1
        elif key > SELECTOR:  # GT: top of the stack is the pivot.
            target = int.from_bytes(jump[1:], "big")
            if target < pos or not code.startswith(b"\x5b", target):
                return False
            pos = target
    return False


def is_balance_call(data):
    calldata = raw(data)
    return len(calldata) == 36 and calldata[:16] == SELECTOR + bytes(12)


def diagnose(row, code=None):
    """Only interpret matching outcomes for canonical balance calls."""
    if not is_balance_call(row["data"]) or row["status"] == "MISMATCH":
        return
    response = row["mainnet"]
    value = raw(response["value"])
    info = {"balance_raw": None}
    if response["reverted"]:
        reason = "CALL_REVERTED"
        if not value and code is not None and missing_balance_branch(raw(code)):
            reason = "NONSTANDARD_NO_BALANCE_OF"
    elif len(value) == 32:
        reason = "UINT256_RETURNED"
        info["balance_raw"] = str(int.from_bytes(value, "big"))
    elif not value:
        reason = "EMPTY_RETURN"
    else:
        reason = "NONSTANDARD_RETURN_LENGTH"
        row["status"] = "UNVERIFIED_FORMAT"
    info["reason"] = reason
    row["balance_check"] = info
