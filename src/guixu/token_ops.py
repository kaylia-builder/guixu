"""Local token operations. No transaction input or call data is accepted from the browser."""

from . import assets, discovery, funding, portfolio, sandbox
from .assets import RECEIVER
from .discovery import ALL, APPROVAL, SINGLE, TRANSFER, ZERO, address
from .mainnet import word
from .migration import require
from .protocol import digest, raw


def asset(standard, contract, token_id=None, operator=None, *, single=False):
    require(standard in ("ERC-20", "ERC-721", "ERC-1155"), "unknown asset interface")
    raw(contract, 20)
    require(contract not in (RECEIVER, ZERO), "invalid token contract")
    if standard == "ERC-20":
        require(token_id is None, "unexpected token ID")
    elif token_id is not None:
        word(str(token_id))
        token_id = str(int(token_id))
    if operator is not None:
        raw(operator, 20)
        require(operator != ZERO, "zero operator")
    if single:
        require(
            standard == "ERC-721" and token_id is not None and operator,
            "invalid single approval",
        )
    permission = (
        "none"
        if not operator
        else "allowance"
        if standard == "ERC-20"
        else "single"
        if single
        else "all"
    )
    return {
        "standard": standard,
        "contract": contract,
        "tokenId": token_id,
        "operator": operator,
        "permission": permission,
        "symbol": discovery.KNOWN.get(contract, standard),
    }


def query(to, signature, *values):
    data = digest(signature.encode())[:4].hex() + "".join(word(str(v))[2:] for v in values)
    return {"to": to, "data": "0x" + data}


def views(unit, owner):
    token, n, operator = unit["contract"], unit["tokenId"], unit["operator"]
    kind = unit["standard"]
    result = {}
    if kind != "ERC-1155" or n is not None:
        for key, who in (("sender", owner), ("receiver", RECEIVER)):
            result[key] = (
                query(token, "balanceOf(address,uint256)", who, n)
                if kind == "ERC-1155"
                else query(token, "balanceOf(address)", who)
            )
    if kind == "ERC-20":
        if unit.get("includeDecimals"):
            result["decimals"] = query(token, "decimals()")
        if operator:
            result["approval"] = query(token, "allowance(address,address)", owner, operator)
    if kind == "ERC-721" and n is not None:
        result["owner"] = query(token, "ownerOf(uint256)", n)
        result["approved"] = query(token, "getApproved(uint256)", n)
    if unit["permission"] in ("all", "single"):
        result["operator"] = query(token, "isApprovedForAll(address,address)", owner, operator)
    return result


def action(unit, owner, name):
    contract, n, operator = unit["contract"], unit["tokenId"], unit["operator"]
    if name == "revoke":
        require(operator and operator != owner, "invalid grant")
        if unit["permission"] == "single":
            return query(contract, "approve(address,uint256)", ZERO, n)
        if unit["permission"] == "allowance":
            return query(contract, "approve(address,uint256)", operator, 0)
        return query(contract, "setApprovalForAll(address,bool)", operator, 0)
    require(name in ("direct", "use", "denied"), "unknown token action")
    if unit["standard"] == "ERC-20":
        if name == "direct":
            return query(contract, "transfer(address,uint256)", RECEIVER, 1)
        n = 1
    require(n is not None, "missing token ID")
    if unit["standard"] == "ERC-1155":
        return query(
            contract,
            "safeTransferFrom(address,address,uint256,uint256,bytes)",
            owner,
            RECEIVER,
            n,
            1,
            160,
            0,
        )
    return query(contract, "transferFrom(address,address,uint256)", owner, RECEIVER, n)


def execute(h, state, caller, queries, *, probe=False, worker=None):
    require(caller and caller != RECEIVER and RECEIVER not in state, "invalid local recipient")
    # EELS sees a fresh local EOA when a token checks the receiver's code. Its
    # token balances still come from the token contract's proven storage.
    alloc = state | {RECEIVER: {"balance": "0x0", "nonce": "0x0", "storage": {}, "code": "0x"}}
    payload = {"header": h, "caller": caller, "alloc": alloc, "queries": queries}
    if worker is not None:
        return worker(payload, probe=probe)
    return portfolio.execute(payload, sandbox.engine_path().with_name("python"), probe=probe)


def decode(key, value):
    if key in ("owner", "approved"):
        return address(value)
    number = int.from_bytes(raw(value, 32), "big")
    if key == "operator":
        require(number in (0, 1), "invalid operator flag")
    if key == "decimals":
        require(number <= 255, "invalid decimals")
    return str(number)


def read(h, state, owner, unit, *, worker=None):
    qs = views(unit, owner)
    require(qs, "empty balance check")
    results = execute(h, state, owner, list(qs.values()), worker=worker)
    values = {}
    for key, r in zip(qs, results, strict=True):
        require(not r["error"], "unproven asset view")
        values[key] = decode(key, r["value"])
    return values


def has_grant(unit, before):
    if unit["permission"] == "allowance":
        return int(before["approval"]) > 0
    if unit["permission"] == "single":
        return before["approved"] == unit["operator"]
    return before.get("operator") == "1"


def remaining_grant(unit, after):
    """Revoking an NFT approval need not remove all rights over the token."""
    if unit["standard"] != "ERC-721" or not unit["operator"]:
        return False
    return after.get("approved") == unit["operator"] or after.get("operator") == "1"


def holds(unit, before, owner):
    if unit["standard"] == "ERC-721":
        return before.get("owner") == owner and int(before["sender"]) > 0
    return int(before.get("sender", "0")) > 0


def check_events(unit, owner, name, logs, before, after):
    def log(topic, *indexed, data="0x"):
        return {
            "address": unit["contract"],
            "topics": [topic, *[word(str(a)) for a in indexed]],
            "data": data,
        }

    n, operator = unit["tokenId"], unit["operator"]
    if name == "revoke":
        expected = {
            "allowance": lambda: log(APPROVAL, owner, operator, data=word("0")),
            "all": lambda: log(ALL, owner, operator, data=word("0")),
            "single": lambda: log(APPROVAL, owner, ZERO, n),
        }[unit["permission"]]()
        require(logs == [expected], "approval event mismatch")
        return
    kind = unit["standard"]
    if kind == "ERC-1155":
        caller = operator if name == "use" else owner
        move = log(SINGLE, caller, owner, RECEIVER, data=word(n) + word("1")[2:])
    elif kind == "ERC-721":
        move = log(TRANSFER, owner, RECEIVER, n)
        if logs and logs[0] == log(APPROVAL, owner, ZERO, n):
            logs = logs[1:]
    else:
        move = log(TRANSFER, owner, RECEIVER, data=word("1"))
        if name == "use" and "approval" in after:
            approval = log(APPROVAL, owner, operator, data=word(after["approval"]))
            if logs in ([approval, move], [move, approval]):
                logs = [move]
    require(logs == [move], "transfer event mismatch")


def expected_change(unit, owner, name, before, after):
    if name == "revoke":
        require(has_grant(unit, before), "no approval to revoke")
        changed = {
            "single": {"approved": ZERO},
            "all": {"operator": "0"},
            "allowance": {"approval": "0"},
        }
        expected = before | changed[unit["permission"]]
    else:
        require(holds(unit, before, owner), "asset not held")
        expected = dict(
            before,
            sender=str(int(before["sender"]) - 1),
            receiver=str(int(before["receiver"]) + 1),
        )
        if unit["standard"] == "ERC-721":
            expected.update(owner=RECEIVER, approved=ZERO)
        if name == "use":
            require(has_grant(unit, before), "no live grant")
            if unit["permission"] == "allowance":
                value = int(before["approval"])
                if value != 2**256 - 1 or after["approval"] != before["approval"]:
                    expected["approval"] = str(value - 1)
    require(after == expected, "unexpected token poststate")


def permission_denial(unit, state, result, *, owner=None):
    data = raw(result["value"])
    if unit["contract"] == assets.WETH:
        return (
            not data
            and result.get("revertPc") == 0x843
            and digest(raw(state[assets.WETH]["code"])).hex() == assets.CODE_HASH
        )
    # Only a recognized authorization error counts. An arbitrary revert is inconclusive.
    if (
        data[:4] == bytes.fromhex("08c379a0")
        and len(data) >= 68
        and int.from_bytes(data[4:36], "big") == 32
    ):
        n = int.from_bytes(data[36:68], "big")
        if len(data) != 68 + ((n + 31) // 32) * 32 or any(data[68 + n :]):
            return False
        known = {
            "ERC-20": {
                b"ERC20: insufficient allowance",
                b"ERC20: transfer amount exceeds allowance",
            },
            "ERC-721": {
                b"ERC721: transfer caller is not owner nor approved",
                b"ERC721: caller is not token owner or approved",
                b"ERC721: caller is not token owner nor approved",
            },
            "ERC-1155": {
                b"ERC1155: caller is not owner nor approved",
                b"ERC1155: caller is not token owner or approved",
            },
        }
        return data[68 : 68 + n] in known[unit["standard"]]
    op = unit["operator"]
    if unit["standard"] == "ERC-20":
        error = query("", "ERC20InsufficientAllowance(address,uint256,uint256)", op, 0, 1)
        return data == raw(error["data"])
    if unit["standard"] == "ERC-721":
        error = query("", "ERC721InsufficientApproval(address,uint256)", op, unit["tokenId"])
        return data == raw(error["data"])
    if unit["standard"] == "ERC-1155" and owner:
        error = query("", "ERC1155MissingApprovalForAll(address,address)", op, owner)
        return data == raw(error["data"])
    return False


def message(h, state, owner, unit, name, *, before=None):
    """Isolated message projection. This never signs for another party."""
    before = before if before is not None else read(h, state, owner, unit)
    caller = unit["operator"] if name in ("use", "denied") else owner
    require(caller and (name not in ("use", "denied") or caller != owner), "invalid caller")
    call = action(unit, owner, name)
    (r,) = execute(h, state, caller, [call], probe=True)
    require("missing" not in r and "writes" in r, "missing operation dependency")
    evidence = dict(
        before=before,
        caller=caller,
        receipt=None,
        mode="LOCAL_CALLER_ASSUMPTION" if caller != owner else "LOCAL_PROJECTION",
        call=call,
        **r,
    )
    if name == "denied":
        require(
            not has_grant(unit, before)
            and not remaining_grant(unit, before)
            and r["error"] == "Revert"
            and not r["writes"]
            and not r["logs"]
            and permission_denial(unit, state, r, owner=owner),
            "unconfirmed permission denial",
        )
        return state, dict(evidence, after=before, status="EXPECTED_DENIAL")
    # A token may refuse the call without touching storage. For holder branches
    # independently check the signed frame, settlement and all balances below.
    if name in ("direct", "revoke") and not r["writes"] and not r["logs"]:
        if r["error"] == "Revert":
            return state, dict(evidence, after=before, status="REVERTED")
        if unit["standard"] == "ERC-20" and not r["error"] and r["value"] == word("0"):
            return state, dict(evidence, after=before, status="RETURNED_FALSE")
    valid = ("0x", word("1")) if unit["standard"] == "ERC-20" else ("0x",)
    require(not r["error"] and r["value"] in valid, "token call reverted or returned false")
    token = unit["contract"]
    row = state[token]
    require(
        set(r["writes"]) == {token} and r["writes"][token].keys() <= row["storage"].keys(),
        "unproven token write",
    )
    slots = row["storage"] | {k: word(v) for k, v in r["writes"][token].items()}
    updated = state | {token: dict(row, storage=slots)}
    after = read(h, updated, owner, unit)
    expected_change(unit, owner, name, before, after)
    check_events(unit, owner, name, r["logs"], before, after)
    return updated, dict(evidence, after=after, status="SETTLED")


def hydrate(url, h, original, owner, unit):
    """Trace dependencies on a disposable copy. Never admit them without a fresh proof."""
    with portfolio.view_worker(sandbox.engine_path().with_name("python")) as worker:
        return _hydrate(url, h, original, owner, unit, worker)


def _hydrate(url, h, original, owner, unit, worker):
    from . import fork

    tag = {"blockHash": h["hash"], "requireCanonical": True}
    state = {k: dict(row, storage=row["storage"].copy()) for k, row in original.items()}
    reads = list(views(unit, owner).values())
    movable = unit["standard"] == "ERC-20" or unit["tokenId"] is not None
    calls = [action(unit, owner, "direct")] if movable else []
    if unit["operator"]:
        calls.append(action(unit, owner, "revoke"))
    remaining = 48
    for _ in range(30):
        # A zero balance may short-circuit transfer() before it reads all
        # dependencies. Trace the funded path too, but only freeze real slots.
        trial = state
        if unit["standard"] == "ERC-20":
            trial = funding.token_copy(state, unit["contract"], owner)
        results = execute(h, state, owner, reads + calls, probe=True, worker=worker)
        if trial is not state:
            results += execute(h, trial, owner, calls, probe=True, worker=worker)
        if unit["operator"] and movable:
            results += execute(
                h,
                trial,
                unit["operator"],
                [action(unit, owner, "use")],
                probe=True,
                worker=worker,
            )
        missing = set()
        for r in results:
            if "missing" in r:
                x = r["missing"]
                missing.add((x["address"], x.get("slot")))
            for who, writes in r.get("writes", {}).items():
                require(who == unit["contract"], "external storage write")
                missing.update((who, k) for k in writes if k not in state[who]["storage"])
        if not missing:
            # The same static calls must be rechecked after proof verification.
            read(h, state, owner, unit, worker=worker)
            return state
        remaining -= len(missing)
        require(remaining >= 0 and len(state) - len(original) < 6, "asset dependency limit")

        def fetch(pair):
            who, key = pair
            raw(who, 20)
            require(who not in (RECEIVER, owner), "unexpected account dependency")
            if key is None:
                require(who not in state, "duplicate asset account")
                row = fork.account(url, who, tag)
                require(row["code"] != "0x", "unproven external dependency")
                return row
            raw(key, 32)
            require(who in state and key not in state[who]["storage"], "duplicate asset slot")
            value = fork.rpc(url, "eth_getStorageAt", who, hex(int(key, 16)), tag)
            raw(value, 32)
            return value

        pairs = sorted(missing)
        for (who, key), value in zip(pairs, fork.parallel(fetch, pairs), strict=True):
            if key is None:
                state[who] = value
            else:
                state[who]["storage"][key] = value
    raise ValueError("asset dependency limit")


def plan_calls(records, owner):
    calls = {}
    for i, row in enumerate(records):
        unit, before = row["item"], row["before"]
        for name, control, eligible in [
            ("direct", "rollback", holds(unit, before, owner)),
            ("revoke", "revokeRollback", has_grant(unit, before)),
        ]:
            if not eligible:
                continue
            call = action(unit, owner, name)
            for branch in (name, control):
                calls[f"token.{i}.{branch}"] = {
                    "target": call["to"],
                    "data": call["data"],
                    "offset": 1,
                    "rollback": branch == control,
                }
    return calls


def signed(h, state, owner, tx, unit, projection, *, rollback):
    """Require a complete state match as well as event, frame, nonce and fee agreement."""
    from . import rehearsal as engine

    projected, record = projection
    before = engine.account(state, owner)
    price = int(h["baseFeePerGas"], 16)
    budget = tx["gas_limit"] * price
    wire = tx["wire"]
    frame = wire["frames"][2]
    call = record["call"]
    require(
        wire["sender"] == owner
        and int(wire["chainId"], 16) == 31337
        and int(wire["nonce"], 16) == before["nonce"]
        and int(wire["maxPriorityFeePerGas"], 16) == 0
        and int(wire["maxFee"], 16) == budget
        and frame["target"] == call["to"] == unit["contract"]
        and frame["data"] == call["data"]
        and not any(int(f["value"], 16) for f in wire["frames"]),
        "unexpected signed asset call",
    )
    result = {
        "before": record["before"],
        "gas_budget_wei": budget,
        "available_wei": before["balance_wei"],
        "call": call,
        "nonce": before["nonce"],
        "mode": "LOCAL_SIGNED",
    }
    if before["balance_wei"] < budget:
        return None, dict(result, status="INSUFFICIENT_GAS_FUNDS", receipt=None)
    out, data = engine.transition(h, state, wire)
    require(not data["rejected"] and len(data["receipts"]) == 1, "missing asset receipt")
    receipt = data["receipts"][0]
    raw(receipt["transactionHash"], 32)
    raw(data["stateRoot"], 32)
    frames = receipt["frameReceipts"]
    statuses = [f["status"] for f in frames]
    expected_frame = "0x0" if record["status"] == "REVERTED" else "0x1"
    require(not rollback or record["status"] == "SETTLED", "nothing to roll back")
    require(
        receipt["payer"] == owner
        and statuses == ["0x1", "0x1", expected_frame] + (["0x0"] if rollback else []),
        "unexpected asset receipt",
    )
    if rollback:
        require(int(frames[-1]["gasUsed"], 16) == 1, "wrong rollback frame")
    logs = [log for f in frames for log in f["logs"]]
    require(logs == ([] if rollback else record["logs"]), "unconfirmed asset event")
    fee = price * int(receipt["cumulativeGasUsed"], 16)
    require(
        0 < fee <= budget
        and engine.account(out, owner)
        == dict(before, nonce=before["nonce"] + 1, balance_wei=before["balance_wei"] - fee),
        "unexpected asset fee or nonce",
    )
    expected = state if rollback else projected
    require(
        out.keys() == expected.keys()
        and all(
            engine.account(out, a) == engine.account(expected, a)
            for a in expected
            if a != owner
        ),
        "unconfirmed asset storage",
    )
    # The state test omits zero slots. Only reattach the verified keys after full comparison.
    payer = dict(
        out[owner], storage={word(k): word(v) for k, v in out[owner]["storage"].items()}
    )
    checked = expected | {owner: payer}
    after = read(h, checked, owner, unit)
    require(after == record["before" if rollback else "after"], "asset readback mismatch")
    return checked, dict(
        result,
        status="ROLLED_BACK" if rollback else record["status"],
        projectedReturn=record["value"],
        receipt=receipt,
        fee_wei=fee,
        post_nonce=before["nonce"] + 1,
        postLocalRoot=data["stateRoot"],
        after=after,
    )


def exercise(h, state, plan, owner, row, index):
    unit, before = row["item"], row["before"]
    require(read(h, state, owner, unit) == before, "asset changed during migration")
    ops = {}
    result = {"item": unit, "before": before, "afterMigration": before, "operations": ops}
    movable = holds(unit, before, owner)
    grant = has_grant(unit, before)
    branches = {}
    for name, control, eligible in [
        ("direct", "rollback", movable),
        ("revoke", "revokeRollback", grant),
    ]:
        if not eligible:
            continue
        try:
            projection = message(h, state, owner, unit, name, before=before)
        except (KeyError, ValueError):
            ops[name] = {"status": "UNKNOWN", "reason": "本地调用、事件或资产变化未通过核对"}
            continue
        for key in (name, control) if projection[1]["status"] == "SETTLED" else (name,):
            try:
                tx = plan["assets"][f"token.{index}.{key}"]
                checked, ops[key] = signed(
                    h, state, owner, tx, unit, projection, rollback=key == control
                )
                if ops[key]["status"] in ("SETTLED", "ROLLED_BACK"):
                    branches[key] = checked
            except (KeyError, ValueError):
                ops[key] = {"status": "UNKNOWN", "reason": "资产回执、费用或状态未通过核对"}
    if grant and movable:
        for key, source, action_name in [
            ("use", state, "use"),
            ("denied", branches.get("revoke"), "denied"),
            ("restoredUse", branches.get("revokeRollback"), "use"),
        ]:
            if not source:
                continue
            if key == "denied" and remaining_grant(unit, ops["revoke"]["after"]):
                ops[key] = {
                    "status": "REMAINING_GRANT",
                    "reason": "撤销了其中一项授权，同一对象仍有其他有效权限。",
                }
                continue
            try:
                _, record = message(h, source, owner, unit, action_name)
                if key == "restoredUse":
                    require(
                        record["after"] == ops["use"]["after"], "unconfirmed restored grant"
                    )
                ops[key] = record
            except (KeyError, ValueError):
                ops[key] = {
                    "status": "UNKNOWN",
                    "reason": "代入授权方的调用结果或拒绝原因未确认",
                }
    positive = {"SETTLED", "ROLLED_BACK", "EXPECTED_DENIAL"}
    result["status"] = (
        "NOT_RUN"
        if not ops
        else "VERIFIED"
        if all(op["status"] in positive for op in ops.values())
        else "PARTIAL"
    )
    return result
