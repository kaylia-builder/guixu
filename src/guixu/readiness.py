"""Local acceptance of the invited pilot. No login, deployment or RPC by default."""

import argparse
import json
import time
from decimal import Decimal, InvalidOperation

from . import migration, runtime, samples, web, web_worker

# Public exchange wallet, deliberately outside the bundled proof archives.
LIVE_WALLET = "0xf977814e90da44bfa03b6295a0616a897441acec"


def verify_installation():
    from . import beta

    beta.verify_installation()


def native_ok(key, report):
    probe = report["native_probe"]
    gap = int(report["review"]["fees"]["native_probe"]["shortfallWei"])
    received = int(probe["receiver_delta_wei"])
    if key in ("usdc", "erc1155"):
        return probe["status"] == "INSUFFICIENT_TRANSFER_BALANCE" and received == 0 and gap > 0
    return probe["status"] == "SUCCESS" and received == 10**16 and gap == 0


def evidence_ok(key, read, result):
    migration_step, rollback = result["migration"], result["rollback"]
    if not (
        read["executionHost"] == result["executionHost"] == "INVITED_SERVER"
        and read["sandbox"]["status"] == "VERIFIED_SCOPE"
        and result["executionChain"] == 31337
        and all(
            read[k] == result[k]
            for k in ("address", "hash", "block", "mainnetRoot", "localRoot", "provider")
        )
        and result["views"] == len(read["checks"]) > 0
        and read["balanceWei"]
        == result["initial"]["balance_wei"]
        == migration_step["before"]["balance_wei"]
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
    if key == "live":
        return (
            read["address"] == LIVE_WALLET
            and not read.get("sample")
            and not result.get("sample")
            and read["source"] == result["source"] == "MAINNET"
            and read["sourceChain"] == result["sourceChain"] == 1
            and len(read["checks"]) == 8
            and result["inventory"]["status"] == "SCOPED"
            and len(result["assetResults"]) == len(result["inventory"]["verified"]) <= 6
        )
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


def rehearsal(app, owner, key, provider):
    if key == "live":
        code, read = app.check(
            owner,
            "/api/sandbox",
            {
                "X-Public-Address": LIVE_WALLET,
                "X-Guixu-Provider": provider,
                "X-Guixu-Assets": "extended",
            },
        )
    else:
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
        details = (
            test_account(app, owner)
            if key == "test-account"
            else rehearsal(app, owner, key, provider)
        )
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
        details["readMs"] = counts["sandbox"]["elapsedMs"]
        if not details["rpcCalls"] or counts["conditional"]["rpcCalls"]:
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
    for key in [*samples.SAMPLES, "test-account"] + (["live"] if provider else []):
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
