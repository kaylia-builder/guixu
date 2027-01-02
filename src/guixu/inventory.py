"""Screen a bounded set of mainnet assets, then prove and re-execute the selected calls."""

from . import discovery as d
from . import fork
from . import token_ops as t
from .assets import PERMIT2, RECEIVER, WETH
from .fork_plan import USDC, USDT
from .mainnet import RPCFailure, word
from .migration import require
from .protocol import qty, raw

MAX_ITEMS = 6
MAX_EVENT_ITEMS = 12
MAX_OPERATORS = 3
MAX_IDS = 2


def select(url, owner, tag, events, *, trials=False):
    """An RPC screening hit is only a reason to fetch proofs, not an accepted balance."""
    candidates = list(dict.fromkeys(events["tokens"]))
    operators = events["operators"]
    skipped = max(0, len(candidates) - MAX_EVENT_ITEMS)
    candidates = candidates[:MAX_EVENT_ITEMS]
    candidates += [("ERC-20", a, None) for a in d.TOKENS]
    candidates += [("ERC-721", a, None) for a in d.COLLECTIONS]
    candidates += [("ERC-1155", a, None) for a in d.EDITIONS]
    known = {token for _, token, _ in candidates}
    for token in list(operators)[:MAX_EVENT_ITEMS]:
        if token not in known:
            candidates.append(
                ("ERC-1155" if token in d.EDITIONS else "collection", token, None)
            )
    skipped += max(0, len(operators) - MAX_EVENT_ITEMS)
    candidates = list(dict.fromkeys(candidates))

    def inspect(candidate):
        kind, token, n = candidate
        unknown = []
        selected = []
        excluded = 0

        def number(signature, *args):
            try:
                result = fork.call(url, owner, t.query(token, signature, *args), tag)
                if not result["error"]:
                    return int.from_bytes(raw(result["value"], 32), "big")
            except (TypeError, KeyError, ValueError):
                pass
            label = signature.split("(")[0]
            if label == "tokenOfOwnerByIndex":
                label += f"（持有人列表索引 {args[1]}）"
            elif label in ("allowance", "isApprovedForAll"):
                label += f"（授权对象 {args[1]}）"
            unknown.append(
                {
                    "contract": token,
                    "tokenId": n,
                    "reason": label + " 未取得可核验返回值",
                }
            )
            return None

        if token in (owner, RECEIVER):
            return [], [{"contract": token, "reason": "资产地址与本地账户冲突"}], 0
        if kind == "collection":
            if number("supportsInterface(bytes4)", 0xD9B67A26 << 224) == 1:
                kind = "ERC-1155"
            elif number("supportsInterface(bytes4)", 0x80AC58CD << 224) == 1:
                kind = "ERC-721"
            else:
                return [], [{"contract": token, "reason": "检测到授权，未识别 NFT 接口"}], 0

        default = PERMIT2 if kind == "ERC-20" else d.SEAPORT
        targets = list(dict.fromkeys([*operators.get(token, []), default]))
        excluded += max(0, len(targets) - MAX_OPERATORS)
        targets = [a for a in targets[:MAX_OPERATORS] if a not in (owner, RECEIVER, d.ZERO)]
        if kind == "ERC-20":
            balance = number("balanceOf(address)", owner)
            grants = [op for op in targets if number("allowance(address,address)", owner, op)]
            if trials and token in (USDC[1], USDT) and balance == 0 and not grants:
                unit = t.asset(kind, token)
                unit.update(includeDecimals=True, trial=True)
                selected.append((False, unit))
            if balance or grants:
                for op in grants or [None]:
                    # WETH9 + Permit2 is already checked in the baseline. Include
                    # explicit non-zero grants for the separate delegated-use test.
                    if token == WETH and not op:
                        continue
                    unit = t.asset(kind, token, None, op)
                    unit["includeDecimals"] = True
                    selected.append((bool(op), unit))
            return selected, unknown, excluded

        active = [
            op for op in targets if number("isApprovedForAll(address,address)", owner, op) == 1
        ]
        ids = []
        if kind == "ERC-721":
            if n is None:
                count = number("balanceOf(address)", owner)
                if count:
                    excluded += max(0, count - MAX_IDS)
                    for i in range(min(count, MAX_IDS)):
                        found = number("tokenOfOwnerByIndex(address,uint256)", owner, i)
                        if found is not None:
                            ids.append(str(found))
            else:
                ids = [n]
        elif n is not None and number("balanceOf(address,uint256)", owner, n):
            ids = [n]
        held = False
        for token_id in ids:
            approved = None
            if kind == "ERC-721":
                if number("ownerOf(uint256)", token_id) != int(owner, 16):
                    continue
                value = number("getApproved(uint256)", token_id)
                if value and value < 2**160:
                    approved = f"0x{value:040x}"
            held = True
            if approved and approved not in (owner, RECEIVER):
                selected.append((True, t.asset(kind, token, token_id, approved, single=True)))
            if active:
                selected.extend((True, t.asset(kind, token, token_id, op)) for op in active)
            elif not approved:
                selected.append((False, t.asset(kind, token, token_id)))
        if active and not held:
            selected.extend((True, t.asset(kind, token, None, op)) for op in active)
        return selected, unknown, excluded

    rows = fork.parallel(inspect, candidates)
    selected = {}
    unknown = []
    for hits, gaps, extra in rows:
        skipped += extra
        unknown.extend(gaps)
        for granted, unit in hits:
            key = (unit["contract"], unit["tokenId"], unit["permission"], unit["operator"])
            selected[key] = (granted, unit)
    # Drop a collection-only fallback when the same grant has a specific, held ID.
    with_id = {(a, p, op) for a, n, p, op in selected if n is not None}
    ordered = sorted(
        (
            hit
            for (a, n, p, op), hit in selected.items()
            if n is not None or (a, p, op) not in with_id
        ),
        key=lambda pair: (not pair[0], pair[1]["contract"] not in d.KNOWN),
    )
    # Reserve room for each available interface, even on a busy exchange account.
    items = []
    for standard in ("ERC-20", "ERC-721", "ERC-1155"):
        match = next(
            (u for _, u in ordered if u["standard"] == standard and not u.get("trial")), None
        )
        if match:
            items.append(match)
    items.extend(u for _, u in ordered if u not in items and not u.get("trial"))
    # Empty stablecoins may use spare capacity only, never displace a holding or grant.
    items.extend(u for _, u in ordered if u.get("trial"))
    skipped += max(0, len(items) - MAX_ITEMS)
    return {
        "items": items[:MAX_ITEMS],
        "unknown": unknown,
        "skipped": skipped,
        "screened": len(candidates),
    }


def expand(url, header, owner, state, progress):
    tag = {"blockHash": header["hash"], "requireCanonical": True}
    progress("正在扫描近期转移与授权事件")
    events = d.events(url, owner, qty(header["number"]))
    progress("正在筛选 ERC-20、ERC-721 和 ERC-1155 持仓与权限")
    selection = select(url, owner, tag, events, trials=USDC[1] in state)
    items = selection.pop("items")
    scan = {k: v for k, v in events.items() if k not in ("tokens", "operators")}
    records = []
    for i, unit in enumerate(items):
        progress(f"正在收集资产依赖 · {i + 1}/{len(items)} · {unit['symbol']}")
        try:
            trial = t.hydrate(url, header, state, owner, unit)
            qs = t.views(unit, owner)
            refs = fork.parallel(lambda q: fork.call(url, owner, q, tag), qs.values())
            require(all(not r["error"] for r in refs), "incomplete asset views")
            before = {k: t.decode(k, r["value"]) for k, r in zip(qs, refs, strict=True)}
            if unit.get("trial"):
                require(before["sender"] == "0", "stale trial")
            else:
                require(
                    t.holds(unit, before, owner) or t.has_grant(unit, before), "stale asset"
                )
            if unit["standard"] == "ERC-721" and unit["tokenId"] is not None:
                require(before["owner"] == owner, "wrong NFT owner")
            if unit["permission"] != "none":
                require(t.has_grant(unit, before), "stale grant")
        except (ValueError, KeyError, TypeError, OSError) as exc:
            selection["unknown"].append(
                {
                    **unit,
                    "reason": str(exc)
                    if isinstance(exc, RPCFailure)
                    else "依赖、持仓或授权范围不完整，未执行",
                }
            )
            continue
        state = trial
        records.append({"item": unit, "before": before, "queries": qs})
    return state, {
        "status": "SCOPED",
        "scan": scan,
        "builtins": d.KNOWN,
        "limit": MAX_ITEMS,
        "verified": records,
        **selection,
    }


def confirm(header, state, owner, inventory):
    """Replay the union of asset views and check every original RPC observation."""
    queries = {}
    entries = []
    for entry in inventory["verified"]:
        views = t.views(entry["item"], owner)
        require(views and views.keys() == entry["before"].keys(), "incomplete asset views")
        for field, query in views.items():
            key = (query["to"], query["data"])
            queries[key] = query
            entries.append((field, key, entry["before"][field]))
    if not queries:
        return {}
    results = t.execute(header, state, owner, list(queries.values()))
    replayed = dict(zip(queries, results, strict=True))
    confirmed = {}
    for field, key, observed in entries:
        result = replayed[key]
        require(not result["error"], "unproven asset view")
        require(t.decode(field, result["value"]) == observed, "asset snapshot differs from RPC")
        # Asset return values are canonical single ABI words. Keep the node's
        # observation, never substitute an EELS result for an upstream read.
        confirmed[key] = word(observed)
    return confirmed
