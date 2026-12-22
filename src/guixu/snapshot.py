"""Pin and check a real-account prestate offline. No signing or transactions."""

import json

import rlp
from trie import HexaryTrie

from . import portfolio, sandbox
from .fork_plan import default_plan
from .mainnet import verified_alloc, word
from .protocol import digest, qty, raw

# A matching eth_call sender alone does not bind an ABI owner argument.
OWNER_CALLS = {
    digest(signature.encode())[:4]: size
    for signature, size in (
        ("balanceOf(address)", 36),
        ("getUserConfiguration(address)", 36),
        ("getUserAccountData(address)", 36),
        ("getAssetsIn(address)", 36),
        ("userBasic(address)", 36),
        ("allowance(address,address)", 68),
        ("isApprovedForAll(address,address)", 68),
        ("balanceOf(address,uint256)", 68),
    )
}
# These calls describe metadata or a token ID, not a wallet balance.
TOKEN_CALLS = {
    digest(b"decimals()")[:4]: 4,
    digest(b"ownerOf(uint256)")[:4]: 36,
    digest(b"getApproved(uint256)")[:4]: 36,
}


def load_snapshot(source, address, block, expected_hash):
    owner = raw(address, 20)
    raw(expected_hash, 32)
    if source.is_dir():
        payload, views = portfolio.load_bundle(source, expected_hash)
    else:
        snapshot = portfolio.read(source)
        alloc = verified_alloc(snapshot, expected_hash)
        payload = {
            "alloc": alloc,
            "header": snapshot["header"],
            "caller": next(iter(alloc)),
            "queries": [],
        }
        views = []
    if raw(payload["caller"], 20) != owner:
        raise ValueError("unexpected wallet address")
    if qty(payload["header"]["number"]) != block:
        raise ValueError("unexpected wallet block number")
    for view in views:
        if view.get("chainId", 1) != 1:
            raise ValueError("unexpected view chain")
        for key in ("block", "blockNumber"):
            number = view.get(key, block)
            if (qty(number) if isinstance(number, str) else number) != block:
                raise ValueError("unexpected view block number")
        data = raw(view["data"])
        size = OWNER_CALLS.get(data[:4])
        if size and (len(data) != size or data[4:36] != owner.rjust(32, b"\0")):
            raise ValueError("query owner differs from wallet address")
    return payload, views


def checked_alloc(expected, output):
    """Check the whole isolated trie and retain only slots with input proofs."""
    result = output["result"]
    if result["receipts"] or result["rejected"] or qty(result["gasUsed"]):
        raise ValueError("unexpected transaction activity")
    if output["alloc"].keys() != expected.keys():
        raise ValueError("sandbox account set mismatch")
    state = HexaryTrie({})
    restored = {}
    for address, original in expected.items():
        actual = output["alloc"][address]
        # t8n emits short slot keys, even-length numbers and omits zero values.
        slots = {word(k): word(v) for k, v in actual["storage"].items()}
        if len(slots) != len(actual["storage"]):
            raise ValueError("duplicate sandbox storage key")
        for key in original["storage"]:
            slots.setdefault(key, word("0"))
        nonce = int(actual["nonce"], 16)
        balance = int(actual["balance"], 16)
        code = raw(actual["code"])
        account = {
            "nonce": hex(nonce),
            "balance": hex(balance),
            "code": "0x" + code.hex(),
            "storage": slots,
        }
        if account != original:
            raise ValueError(f"sandbox account or storage mismatch for {address}")
        storage_root, _ = sandbox.local_roots(address, account)
        state[digest(raw(address, 20))] = rlp.encode(
            [nonce, balance, storage_root, digest(code)]
        )
        restored[address] = account
    if raw(result["stateRoot"], 32) != state.root_hash:
        raise ValueError("sandbox local state root mismatch")
    return restored


def query_key(query):
    return query["to"].lower(), query["data"].lower()


def compare_queries(address, views, results, alloc):
    defaults = {query_key(q): q for q in default_plan(1, address)}
    seen = set()
    checks = []
    gaps = [{"scope": "portfolio", "reason": "UNLISTED_ASSETS", "status": "UNVERIFIED"}]
    for view, result in zip(views, results, strict=True):
        key = query_key(view)
        seen.add(key)
        row = portfolio.compare_view(view, result, alloc[key[0]]["code"])
        data = raw(view["data"])
        if (
            row["status"] == "MATCH"
            and data[:4] not in OWNER_CALLS
            and TOKEN_CALLS.get(data[:4]) != len(data)
        ):
            row["status"] = "UNVERIFIED_QUERY"
        row["source"] = "DEFAULT" if key in defaults else "MANUAL"
        identity = {k: row[k] for k in ("to", "data", "label")}
        if key not in defaults:
            gaps.append(
                dict(
                    identity,
                    scope="default_plan",
                    reason="NOT_IN_DEFAULT_PLAN",
                    status="UNCOVERED",
                )
            )
        if row["status"] != "MATCH":
            reason = "MISSING_STATE" if "missing" in result else row["status"]
            gaps.append(dict(identity, scope="replay", reason=reason, status="UNVERIFIED"))
        checks.append(row)
    for key, query in defaults.items():
        if key not in seen:
            gaps.append(
                dict(query, scope="snapshot", reason="NOT_QUERIED", status="UNVERIFIED")
            )
    return checks, gaps


def check_snapshot(source, address, block, expected_hash, evm, out):
    if out.exists():
        raise ValueError("choose a new output directory")
    payload, views = load_snapshot(source, address, block, expected_hash)
    address = payload["caller"]
    header, alloc = payload["header"], payload["alloc"]
    output = sandbox.import_alloc(evm, header, alloc)
    restored = checked_alloc(alloc, output)

    # Replay from t8n output with the same EELS installation, never with RPC values.
    results = []
    if views:
        results = portfolio.execute(dict(payload, alloc=restored), evm.with_name("python"))
    checks, gaps = compare_queries(address, views, results, restored)
    matched = sum(c["status"] == "MATCH" for c in checks)
    mismatched = sum(c["status"] == "MISMATCH" for c in checks)
    listed_calls = "UNVERIFIED"
    if mismatched:
        listed_calls = "MISMATCH"
    elif checks and matched == len(checks):
        listed_calls = "VERIFIED"
    report = {
        "environment": "REAL_ACCOUNT_SIMULATION",
        "engine": "ethereum-spec-evm / EELS Bogota",
        "scope": "Proven accounts and slots, listed read-only calls only",
        "verification": {
            "initial_state": "VERIFIED",
            "listed_calls": listed_calls,
            "old_key_authorization": "UNVERIFIED",
            "conditional_simulation": "NOT_RUN",
            "migration": "NOT_RUN",
        },
        "chainId": 1,
        "address": address,
        "block": block,
        "blockHash": header["hash"],
        "mainnet_state_root": header["stateRoot"],
        "local_state_root": output["result"]["stateRoot"],
        "initial_balance_wei": {
            "snapshot": str(qty(alloc[address]["balance"])),
            "eels": str(qty(restored[address]["balance"])),
        },
        "nonce": qty(restored[address]["nonce"]),
        "matched": matched,
        "mismatched": mismatched,
        "unverified": len(checks) - matched - mismatched,
        "checks": checks,
        "uncovered_items": gaps,
    }
    out.mkdir(mode=0o700, parents=True)
    for name, data in (("input", payload), ("sandbox", output), ("report", report)):
        (out / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
    return report
