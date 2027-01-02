"""Disposable balance overlays for the web rehearsal. No RPC or signing."""

from . import assets
from .fork_plan import USDC, USDT
from .mainnet import word
from .protocol import digest, qty, raw

# Only supported Ethereum mainnet balance mappings. Never replace a nonzero
# word, including a packed flag such as USDC's blacklist bit.
BALANCE_SLOTS = {assets.WETH: "3", USDC[1]: "9", USDT: "2"}


def token_copy(state, token, owner):
    """Return a copy with one test unit, or the same state if ineligible."""
    if token not in BALANCE_SLOTS or token not in state:
        return state
    row = state[token]
    key = assets.slot(owner, BALANCE_SLOTS[token])
    if row["storage"].get(key) != word("0"):
        return state
    if token == assets.WETH and digest(raw(row["code"])).hex() != assets.CODE_HASH:
        return state
    return state | {token: dict(row, storage=row["storage"] | {key: word("1")})}


def native_budget(plan, price):
    """Reserve for either rollback or migration followed by the largest branch."""

    def required(tx):
        return tx["gas_limit"] * price + sum(qty(f["value"]) for f in tx["wire"]["frames"])

    followup = max(
        required(tx)
        for tx in (plan["small_probe"], plan["native_probe"], *plan["assets"].values())
    )
    return max(required(plan["rollback"]), required(plan["migration"]) + followup)
