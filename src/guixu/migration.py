"""Check the local migration and its independent rollback and authorization controls."""

import json
import os
import signal
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from .protocol import raw
from .reports import write_local

REVISION = "58942c65b3f1e13b4fc513d5a0b0ab22455ae252"
FEE_WEI = 7
AMOUNT = 10**16
# Step -> (input checkpoint, outgoing amount, expected nonce, code state).
# Every probe starts with its own copy of its parent, never a sibling's output.
STEPS = {
    "old_transfer": (None, AMOUNT, 1, "plain"),
    "deploy_wallet": ("old_transfer", 0, 2, "plain"),
    "delegate": ("deploy_wallet", 0, 4, "enabled"),
    "atomic_rollback": ("delegate", 0, 5, "enabled"),
    "migrate": ("delegate", 0, 5, "disabled"),
    "rollback_old_transfer": ("atomic_rollback", AMOUNT, 6, "enabled"),
    "rollback_old_frame": ("atomic_rollback", AMOUNT, 6, "enabled"),
    "rollback_clear": ("atomic_rollback", 0, 6, "plain"),
    "rollback_pq": ("atomic_rollback", 0, 5, "enabled"),
    "migrated_old_transfer": ("migrate", 0, 5, "disabled"),
    "migrated_old_frame": ("migrate", 0, 5, "disabled"),
    "migrated_clear": ("migrate", 0, 5, "disabled"),
    "other_pq": ("migrate", 0, 5, "disabled"),
    "pq_transfer": ("migrate", AMOUNT, 6, "disabled"),
}
REJECTIONS = {
    "rollback_pq": "VERIFY frame failed",
    "migrated_old_transfer": "ECDSA-disabled delegation",
    "migrated_old_frame": "VERIFY frame failed",
    "other_pq": "VERIFY frame failed",
}
FRAMES = {
    "migrate": ["0x1"] * 6,
    "atomic_rollback": ["0x1"] * 4 + ["0x0"],
    "rollback_old_frame": ["0x1"] * 3,
    "pq_transfer": ["0x1"] * 3,
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate(report):
    require(
        report["chain"] == 31337 and report["amount_wei"] == AMOUNT, "invalid test parameters"
    )
    require(0 < int(report["pq_key_id"], 16) < 2**256, "missing PQ key identifier")
    addresses = {raw(report[k], 20) for k in ("address", "wallet", "recipient")}
    require(len(addresses) == 3, "unexpected address collision")
    wallet = report["wallet"][2:]
    markers = {"plain": "0x", "enabled": "0xef0100" + wallet, "disabled": "0xef0101" + wallet}
    steps = {s["name"]: s for s in report["steps"]}
    require(
        len(report["steps"]) == len(STEPS) and steps.keys() == STEPS.keys(), "incomplete run"
    )
    for name, (parent, amount, nonce, mode) in STEPS.items():
        step = steps[name]
        before, after = step["before"], step["after"]
        raw(step["state_root"], 32)
        if parent is None:
            require(
                before
                == {
                    "balance_wei": 10**19,
                    "nonce": 0,
                    "code": "0x",
                    "pq_key_id": "0x0",
                    "self_check": 0,
                    "receiver_wei": 0,
                },
                "expected a fresh EOA",
            )
        else:
            require(before == steps[parent]["after"], f"{name}: wrong starting account")
        require(step["frames"] == FRAMES.get(name, []), f"{name}: unexpected frame result")
        if name in REJECTIONS:
            rejected = step["rejected"]
            require(
                len(rejected) == 1
                and REJECTIONS[name] in rejected[0]["error"]
                and step["gas"] == 0
                and not step["receipts"]
                and step["state_root"] == steps[parent]["state_root"],
                f"{name}: missing rejection or modified state",
            )
        else:
            require(
                not step["rejected"] and step["receipts"] == 1 and step["gas"] > 0,
                f"{name}: transaction not included",
            )
            raw(step["transaction_hash"], 32)
            if name not in FRAMES:
                require(step["status"] == "0x1", f"{name}: transaction failed")
        require(
            after["nonce"] == nonce and after["code"] == markers[mode],
            f"{name}: incorrect nonce or delegation",
        )
        expected_key = report["pq_key_id"] if mode == "disabled" else "0x0"
        require(
            after["pq_key_id"] == expected_key
            and after["self_check"] == int(mode == "disabled"),
            f"{name}: wallet key or self-check mismatch",
        )
        require(
            after["receiver_wei"] - before["receiver_wei"] == amount,
            f"{name}: receiver balance mismatch",
        )
        fee = step["gas"] * FEE_WEI
        sponsored = name.endswith("_clear")
        require(
            before["balance_wei"] - after["balance_wei"] == amount + (0 if sponsored else fee)
            and step["sponsor_before"] - step["sponsor_after"] == (fee if sponsored else 0),
            f"{name}: sender or sponsor balance mismatch",
        )
    require(
        steps["rollback_clear"]["transaction_hash"]
        == steps["migrated_clear"]["transaction_hash"],
        "clear-delegation controls used different transactions",
    )


def _execute(python, progress, timeout, cwd):
    """Stream only public step names and addresses until the final EELS result."""
    command = [python, "-I", Path(__file__).with_name("_bogota_migration.py"), "--events"]
    with subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        text=True,
    ) as proc:

        def stop():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        deadline = threading.Timer(timeout, stop)
        deadline.start()
        result = None
        try:
            for line in proc.stdout:
                event = json.loads(line)
                if "step" in event:
                    require(event["step"] in STEPS, "unexpected migration step")
                    raw(event["address"], 20)
                    if progress:
                        progress(event["step"], event["address"])
                else:
                    result = event
            code = proc.wait()
        except BaseException:
            stop()
            raise
        finally:
            deadline.cancel()
        if code == -signal.SIGALRM:
            raise subprocess.TimeoutExpired(command, 90)
        if code == -signal.SIGKILL:
            raise subprocess.TimeoutExpired(command, timeout)
        require(code == 0 and result is not None, "local migration worker failed")
        return result


def run(out, *, progress=None, timeout=240):
    """With no output path, return only verified evidence and leave nothing on disk."""
    if out is not None and out.exists():
        raise ValueError("choose a new output directory")
    checkout = Path(".guixu/eels")
    python = checkout / ".venv/bin/python"
    if not python.is_file():
        raise ValueError("run scripts/setup_eels.sh first")
    revision = subprocess.check_output(
        ["git", "-C", checkout, "rev-parse", "HEAD"],
        text=True,
        timeout=10,
        stderr=subprocess.DEVNULL,
    ).strip()
    require(revision == REVISION, "unexpected EELS revision")
    subprocess.run(
        ["git", "-C", checkout, "diff", "--quiet", "HEAD", "--"],
        check=True,
        timeout=10,
        stderr=subprocess.DEVNULL,
    )
    # t8n cleans its output directory even when writing to a stream.
    with TemporaryDirectory() as work:
        report = _execute(python.absolute(), progress, timeout, work)
    report.update(
        engine="EELS Bogota",
        revision=revision,
        fee_per_gas_wei=FEE_WEI,
        scope="Ephemeral local accounts and native test ETH only",
    )
    if out is not None:
        out.mkdir(mode=0o700, parents=True)
    try:
        validate(report)
    except (ValueError, KeyError, TypeError, IndexError):
        report["status"] = "FAILED"
        raise
    else:
        report["status"] = "PASS"
    finally:
        if out is not None:
            (out / "migration.json").write_text(json.dumps(report, indent=2) + "\n")
    if out is not None:
        write_local(out, report)
    return report
