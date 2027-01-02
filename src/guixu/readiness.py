"""Local acceptance of the invited pilot. No login, deployment or RPC by default."""

import argparse
import json
import time
from decimal import Decimal, InvalidOperation

from . import account_rehearsal, mainnet, migration, runtime, samples, sandbox, web, web_worker
from .protocol import qty

# Public exchange wallet, deliberately outside the bundled proof archives.
LIVE_WALLET = "0xf977814e90da44bfa03b6295a0616a897441acec"


def verify_installation():
    from . import beta

    beta.verify_installation()


def native_ok(key, report):
    probe = report["native_probe"]
    gap = int(report["review"]["fees"]["native_probe"]["shortfallWei"])
    received = int(probe["receiver_delta_wei"])
    if key in ("usdc", "erc1155") and int(report["sandboxFunding"]["added_wei"]) <= 0:
        return False
    return probe["status"] == "SUCCESS" and received == 10**16 and gap == 0


def evidence_ok(key, read, result):
    migration_step, rollback = result["migration"], result["rollback"]
    funds = result["sandboxFunding"]
    original = int(read["balanceWei"])
    if not (
        read["executionHost"] == result["executionHost"] == "INVITED_SERVER"
        and read["sandbox"]["status"] == "VERIFIED_SCOPE"
        and result["executionChain"] == 31337
        and all(
            read[k] == result[k]
            for k in ("address", "hash", "block", "mainnetRoot", "localRoot", "provider")
        )
        and result["views"] == len(read["checks"]) > 0
        and read["balanceWei"] == result["initial"]["balance_wei"]
        and original + int(funds["added_wei"])
        == max(original, int(funds["required_wei"]))
        == int(funds["balance_wei"])
        == int(migration_step["before"]["balance_wei"])
        and rollback["before"] == migration_step["before"]
        and read["nonce"] == result["initial"]["nonce"]
        and migration_step["status"] == "SUCCESS"
        and rollback["status"] == "FRAME_GAS_LIMIT_REACHED"
        and rollback["before"]["code"] == rollback["after"]["code"]
        and rollback["before"]["storage"] == rollback["after"]["storage"]
        and result["small_probe"]["status"] == "SUCCESS"
        and int(result["small_probe"]["receiver_delta_wei"]) == 10**13
        and native_ok(key, result)
    ):
        return False
    if not (
        result["source"] == "PUBLIC_ARCHIVE"
        and result["sample"] == key
        and result["block"] == samples.SAMPLES[key][0]
    ):
        return False
    if key == "core":
        weth = result["assets"]["WETH"]
        return (
            result["views"] == 8
            and weth["direct"]["status"] == "SETTLED"
            and weth["rollback"]["before"] == weth["rollback"]["after"]
        )
    (asset,) = result["assetResults"]
    ops = asset["operations"]
    return (
        asset["status"] == "VERIFIED"
        and asset["before"]
        == asset["afterMigration"]
        == ops["rollback"]["after"]
        == ops["revokeRollback"]["after"]
        and ops["direct"]["status"] == "SETTLED"
        and ops["revoke"]["status"] == "SETTLED"
        and ops["denied"]["status"] == "EXPECTED_DENIAL"
        and ops["restoredUse"]["after"] == ops["use"]["after"]
    )


def account_check(app, owner, key, provider):
    live = key == "live"
    headers = {"X-Assume-Authorization": "yes"}
    if live:
        headers.update(
            {
                "X-Public-Address": LIVE_WALLET,
                "X-Guixu-Provider": provider,
                "X-Guixu-Consent": "rpc",
            }
        )
    code, data = app.check(owner, "/api/rehearsal" if live else "/api/demo", headers)
    report = data.get("report", {})
    if code != 200 or report.get("status") != "SUCCESS" or "raw" not in data:
        return {"status": "FAIL", "step": "account", "code": code}
    raw = data["raw"]
    snapshot = raw["snapshot"]
    expected = LIVE_WALLET if live else account_rehearsal.EXAMPLE_ADDRESS
    height = samples.SAMPLES[account_rehearsal.EXAMPLE][0]
    row = mainnet.verified_alloc(snapshot, None if live else samples.BLOCKS[height])[expected]
    storage, root = sandbox.local_roots(expected, row)
    original, funded = report["original"], report["funded"]
    switch = original["migration"]
    rollback = original["rollback"]
    small, large = original["small_probe"], original["native_probe"]
    price = qty(snapshot["header"]["baseFeePerGas"])
    start = raw["original"]["migration"]["before"]
    portable = json.dumps(report)
    ok = (
        data["executionHost"] == "INVITED_SERVER"
        and report["schema"] == "guixu.migration.v1"
        and report["revision"] == migration.REVISION
        and report["source"] == ("MAINNET" if live else "PUBLIC_ARCHIVE")
        and report["provider"] == (web.PROVIDERS[provider][0] if live else "dRPC")
        and report["sourceChain"] == 1
        and report["executionChain"] == 31337
        and report["assumedAuthorization"] is True
        and report["block"] == qty(snapshot["header"]["number"])
        and report["hash"] == snapshot["header"]["hash"]
        and data["address"] == snapshot["address"] == expected
        and report["address"] == expected[:6] + "…" + expected[-4:]
        and not any(
            item in portable for item in (expected, "balance_wei", "accountProof", "inventory")
        )
        and [len(s["rows"]) for s in report["sections"]] == [6, 5, 8, 4, 6, 5]
        and report["proof"]
        == {
            "accounts": 1,
            "slots": 0,
            "localRoot": "0x" + root.hex(),
            "storageRoot": "0x" + storage.hex(),
            "mainnetRoot": snapshot["header"]["stateRoot"],
        }
        and int(start["balance_wei"]) == qty(row["balance"])
        and int(start["nonce"]) == qty(row["nonce"])
        and switch["status"] == small["status"] == "SUCCESS"
        and switch["codeBefore"] == "0xef0100"
        and switch["codeAfter"] == "0xef0101"
        and rollback["restored"]
        and rollback["frames"][-1]["gasUsed"] == 1
        and int(small["received_wei"]) == 10**13
        and all(
            step["gasUsed"] > 0 and int(step["fee_wei"]) == step["gasUsed"] * price
            for step in [*original.values(), *funded.values()]
        )
    )
    if live:
        ok = ok and (
            large["status"] == "SUCCESS"
            and int(large["received_wei"]) == 10**16
            and not funded
            and int(raw["added_wei"]) == 0
        )
    else:
        ok = ok and (
            report["block"] == height
            and switch["gasUsed"] == 954848
            and large["status"] == "INSUFFICIENT_TRANSFER_BALANCE"
            and int(large["received_wei"]) == 0
            and funded["native_probe"]["status"] == "SUCCESS"
            and int(funded["native_probe"]["received_wei"]) == 10**16
            and int(raw["added_wei"]) > 0
            and int(start["balance_wei"]) + int(raw["added_wei"])
            == int(raw["funded"]["migration"]["before"]["balance_wei"])
        )
    return {
        "status": "PASS" if ok else "FAIL",
        "verdict": report["status"],
        "block": report["block"],
        "migrationGas": switch["gasUsed"],
        "smallProbe": small["status"],
        "largeProbe": large["status"],
        "fundedProbe": funded.get("native_probe", {}).get("status", "NOT_RUN"),
    }


def rehearsal(app, owner, key):
    code, read = app.check(owner, "/api/sample", {"X-Guixu-Sample": key})
    if code != 200:
        return {"status": "FAIL", "step": "snapshot", "code": code}
    code, result = app.check(
        owner,
        "/api/conditional",
        {
            "X-Snapshot": read["snapshot"],
            "X-Block-Hash": read["hash"],
            "X-Public-Address": read["address"],
            "X-Assume-Authorization": "yes",
        },
    )
    if code != 200:
        return {"status": "FAIL", "step": "conditional", "code": code}
    return {
        "status": "PASS" if evidence_ok(key, read, result) else "FAIL",
        "block": result["block"],
        "checks": result["views"],
        "migrationGas": result["migration"]["gas_used"],
        "smallProbe": result["small_probe"]["status"],
        "largeProbe": result["native_probe"]["status"],
        "assetGroups": len(result["assetResults"]),
        "unverifiedGroups": sum(
            item["status"] != "VERIFIED" for item in result["assetResults"]
        ),
    }


def test_account(app, owner):
    code, job = app.submit(owner)
    if code != 202:
        return {"status": "FAIL", "step": "submit", "code": code}
    path = "/api/jobs/" + job["id"]
    deadline = time.monotonic() + runtime.SECONDS["jobs"] + 25
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.1)
        _, job = app.lookup(owner, path)
    if job["state"] != "passed":
        return {"status": "FAIL", "step": "job"}
    _, raw = app.lookup(owner, path + "/migration.json")
    report = json.loads(raw)
    migration.validate(report)
    return {
        "status": "PASS" if report.get("executionHost") == "INVITED_SERVER" else "FAIL",
        "steps": len(report["steps"]),
    }


def exercise(key, provider):
    app = web.Service(scope="invited", evaluator=web_worker.run, live=key == "live")
    owner = ("self-check", "tab")
    try:
        if key == "test-account":
            details = test_account(app, owner)
        elif key in ("live", "demo"):
            details = account_check(app, owner, key, provider)
        else:
            details = rehearsal(app, owner, key)
    finally:
        code, _ = app.clear(owner)
    details["clean"] = code == 200 and not (
        app.jobs or app.files or app.snapshots or app.checks or app.outcomes
    )
    counts = app.stats.snapshot()
    for name in ("rpcCalls", "rpcBytes", "elapsedMs", "incomplete"):
        details[name] = sum(row[name] for row in counts.values())
    if not details["clean"] or details["incomplete"] or (key != "live" and details["rpcCalls"]):
        details["status"] = "FAIL"
    if key == "live":
        details["provider"] = provider
        if details["rpcCalls"] < 6 or counts["rehearsal"]["rpcCalls"] != details["rpcCalls"]:
            details["status"] = "FAIL"
    return details


def check(*, provider=None, per_hour=None, per_thousand=None):
    if provider is not None and provider not in web.PROVIDERS:
        raise ValueError("unsupported provider")
    rates = {"per_hour": per_hour, "per_thousand": per_thousand}
    runtime.estimate({"elapsedMs": 0, "rpcCalls": 0}, **rates)
    runs = {}
    report = {
        "local": "FAIL",
        "public": "UNVERIFIED",
        "p1.6": "DEFERRED",
        "live": "NOT_RUN",
        "walletFlow": "NOT_RUN",
        "runs": runs,
    }
    try:
        verify_installation()
    except (ImportError, RuntimeError, OSError):
        report["error"] = "Check beta dependencies, pinned EELS and public fixtures"
        return report
    report["engineRevision"] = migration.REVISION
    for key in ["demo", *samples.SAMPLES, "test-account"] + (["live"] if provider else []):
        try:
            run = exercise(key, provider)
            amount = runtime.estimate(run, **rates)
            run["estimatedCost"] = None if amount is None else str(amount)
            runs[key] = run
        except (KeyError, ValueError, TypeError, IndexError, OSError, RuntimeError):
            runs[key] = {"status": "FAIL", "step": "validation", "estimatedCost": None}
    if provider:
        report["live"] = runs["live"]["status"]
        report["walletFlow"] = runs["live"]["status"]
    if all(row["status"] == "PASS" for row in runs.values()):
        report["local"] = "PASS"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rpc",
        choices=web.PROVIDERS,
        help="also test a non-archived public wallet (0xf977…acec) using this provider",
    )
    parser.add_argument("--per-hour", help="price per occupied worker hour")
    parser.add_argument(
        "--per-thousand", help="price per 1,000 RPC attempts, in the same currency"
    )
    args = parser.parse_args()
    try:
        report = check(
            provider=args.rpc,
            per_hour=Decimal(args.per_hour) if args.per_hour is not None else None,
            per_thousand=Decimal(args.per_thousand) if args.per_thousand is not None else None,
        )
    except (InvalidOperation, ValueError):
        parser.error("prices must be finite nonnegative numbers")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["local"] == "PASS" else 1)


if __name__ == "__main__":
    main()
