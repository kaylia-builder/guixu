"""Balance overlays must never change evidence, grant access or hide failed execution."""

from copy import deepcopy

import pytest

from guixu import assets, conditional, fork, funding, inventory, samples, sandbox, token_ops
from guixu.fork_plan import USDC, USDT
from guixu.mainnet import word

OWNER = "0x" + "11" * 20


def test_budget_uses_the_largest_independent_branch_including_rollback():
    def tx(gas, value=0):
        return {"gas_limit": gas, "wire": {"frames": [{"value": hex(value)}]}}

    plan = {
        "migration": tx(5),
        "rollback": tx(8),
        "small_probe": tx(2, 5),
        "native_probe": tx(2, 10),
        "assets": {"transfer": tx(3), "transferRollback": tx(10)},
    }
    assert funding.native_budget(plan, 1) == 17
    assert funding.native_budget(plan, 2) == 30
    assert funding.native_budget(dict(plan, rollback=tx(35)), 2) == 70


@pytest.mark.parametrize("token,slot", [(USDC[1], "9"), (USDT, "2")])
def test_only_explicit_zero_sender_slots_are_eligible(token, slot):
    key = assets.slot(OWNER, slot)
    receiver = assets.slot(assets.RECEIVER, slot)
    state = {token: {"storage": {receiver: word("0")}}}
    assert funding.token_copy(state, token, OWNER) is state
    for value in ("1", str(2**255)):
        state[token]["storage"][key] = word(value)
        assert funding.token_copy(state, token, OWNER) is state
    state[token]["storage"][key] = word("0")
    trial = funding.token_copy(state, token, OWNER)
    assert state[token]["storage"][key] == word("0")
    assert trial[token]["storage"] == {key: word("1"), receiver: word("0")}
    assert funding.token_copy(trial, token, OWNER) is trial
    unknown = "0x" + "aa" * 20
    other = {unknown: state[token]}
    assert funding.token_copy(other, unknown, OWNER) is other


def test_empty_stablecoins_only_use_spare_inventory_capacity(monkeypatch):
    events = {"tokens": [], "operators": {}}
    monkeypatch.setattr(fork, "call", lambda *_: {"error": None, "value": word("0")})
    result = inventory.select("local", OWNER, {}, events, trials=True)
    assert {u["contract"] for u in result["items"]} == {USDC[1], USDT}
    assert all(u["trial"] and u["operator"] is None for u in result["items"])
    held = ["0x" + f"{i:040x}" for i in range(10, 16)]
    events["tokens"] = [("ERC-20", t, None) for t in held]

    def call(url, caller, q, tag):
        return {"error": None, "value": word("1" if q["to"] in held else "0")}

    monkeypatch.setattr(fork, "call", call)
    result = inventory.select("local", OWNER, {}, events, trials=True)
    assert {u["contract"] for u in result["items"]} == set(held)


def test_empty_usdc_and_eth_preserve_allowance_and_snapshot(pinned_eels, monkeypatch):
    # Construct a synthetic zero-balance case using the archived proxy and
    # implementation. Only this test adjusts the input and recomputes its root.
    frozen = samples.load("usdc", lambda _: None)
    addr, alloc, head = frozen["address"], frozen["alloc"], frozen["header"]
    alloc[addr]["balance"] = "0x0"
    alloc[USDC[1]]["storage"][assets.slot(addr, "9")] = word("0")
    row = frozen["inventory"]["verified"][0]
    row["before"] = token_ops.read(head, alloc, addr, row["item"])
    frozen["values"] = [word(v) for v in row["before"].values()]
    imported = sandbox.import_alloc(sandbox.engine_path(), head, alloc)
    frozen["root"] = imported["result"]["stateRoot"]
    original = deepcopy(frozen)
    monkeypatch.setattr(fork, "rpc", lambda *_: pytest.fail("unexpected network"))
    result = conditional.run(frozen)
    assert frozen == original
    assert result["sandboxFunding"]["tokens"] == {USDC[1]: "1"}
    assert result["initial"]["balance_wei"] == 0
    assert result["review"]["positions"][0]["balance"] == "0 USDC"
    assert result["review"]["overview"]["activeGrants"] == 1
    assert result["review"]["overview"]["failures"] == 0
    asset = result["assetResults"][0]
    assert asset["status"] == "VERIFIED"
    assert asset["before"] == asset["afterMigration"] == dict(row["before"], sender="1")
    ops = asset["operations"]
    assert ops["direct"]["after"]["sender"] == "0"
    assert ops["rollback"]["after"] == ops["revokeRollback"]["after"] == asset["before"]
    assert ops["revoke"]["after"]["approval"] == "0"
    assert ops["denied"]["status"] == "EXPECTED_DENIAL"
    assert ops["use"]["after"] == ops["restoredUse"]["after"]
