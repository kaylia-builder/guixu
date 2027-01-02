"""Loopback-only GUIXU service for isolated rehearsals and read-only public account checks."""

import argparse
import json
import os
import re
import secrets
import signal
import subprocess
import threading
import time
import webbrowser
from collections import deque
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from trie.constants import BLANK_NODE_HASH

from . import (
    account_rehearsal,
    conditional,
    initial,
    mainnet,
    migration,
    reports,
    runtime,
    samples,
    statement,
)

CSP = (
    "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'none'; img-src 'self' data:"
)
STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/app.css": ("app.css", "text/css"),
    "/report.js": ("report.js", "text/javascript"),
    "/migration.js": ("migration.js", "text/javascript"),
    "/orbit.js": ("orbit.js", "text/javascript"),
}
ROUTE = re.compile(r"/api/jobs/([a-f0-9]{32})(?:/(report.html|migration.json))?")
MAX_ACTIVE = 2
MAX_JOBS = 128
TTL = 30 * 60


PUBLIC_RPC = "https://ethereum-rpc.publicnode.com"
PROVIDERS = {
    "publicnode": ("PublicNode", PUBLIC_RPC),
    "drpc": ("dRPC", "https://eth.drpc.org"),
}
READS = threading.BoundedSemaphore(2)
SETUP = "本机缺少 EELS 执行器，请在项目目录运行 scripts/setup_eels.sh。"


def local_executor():
    folder = Path(".guixu/eels/.venv/bin")
    return all(
        (folder / name).is_file() and os.access(folder / name, os.X_OK)
        for name in ("python", "ethereum-spec-evm")
    )


def account_record(address, row, header, provider_name, extra):
    code = row["code"]
    kind = "普通账户候选" if code == "0x" else "合约账户"
    if mainnet.is_delegation(code):
        kind = "委托账户"
    amount = int(row["balance"], 16)
    result = {
        **extra,
        "provider": provider_name,
        "address": address.lower(),
        "kind": kind,
        "block": int(header["number"], 16),
        "hash": header["hash"],
        "balanceWei": str(amount),
        "eth": reports.eth(amount),
        "nonce": str(int(row["nonce"], 16)),
        "code": code,
        "bytes": (len(code) - 2) // 2,
    }
    if "sandbox" in result or "accountOnly" in result:
        if "sandbox" in result:
            box = result["sandbox"]
            result.update(
                localRoot=box["localRoot"],
                proofScope=box["proofScope"],
                checks=box["checks"],
                inventory=box.get("inventory"),
            )
        elif code == "0x":
            result["kind"] = "含存储的无代码账户"
        result.update(
            mainnetRoot=header["stateRoot"],
            sourceChain=1,
            base_fee_wei=str(int(header["baseFeePerGas"], 16)),
            initial={
                "nonce": result["nonce"],
                "balance_wei": result["balanceWei"],
                "code": code,
            },
        )
        result["review"] = statement.review(result)
    return 200, statement.exact(result)


def archived(key, progress, save):
    if key not in samples.SAMPLES:
        return 400, {"error": "请选择内置公开样本。"}
    if not local_executor():
        return 503, {"error": SETUP}
    if not READS.acquire(blocking=False):
        return 429, {"error": "本机繁忙，请稍后重试。"}
    try:
        state = samples.load(key, progress)
        header = state["header"]
        addr = state["address"]
        scope = statement.proof_scope(state["alloc"])
        box = {
            "status": "VERIFIED_SCOPE",
            "proofRetries": [],
            "proofStats": state["proofStats"],
            "accounts": len(scope),
            "slots": sum(map(len, scope.values())),
            "proofScope": scope,
            "walletStorageComplete": True,
            "localRoot": state["root"],
            "mainnetRoot": header["stateRoot"],
            "inventory": state["inventory"],
            "checks": [
                {"label": label, "contract": q["to"], "value": str(int(v, 16))}
                for label, q, v in zip(
                    state["labels"], state["queries"], state["values"], strict=True
                )
            ],
        }
        extra = {
            "source": "PUBLIC_ARCHIVE",
            "sample": key,
            "sampleTitle": state["sampleTitle"],
            "sandbox": box,
        }
        result = account_record(addr, state["alloc"][addr], header, state["provider"], extra)
        save(state)
        return result
    except (ValueError, TypeError, KeyError, IndexError, OSError):
        return 422, {"error": "离线公开样本缺失，或区块、证明及重放结果未通过核对。"}
    finally:
        READS.release()


def read_account(
    address, *, build=False, save=None, progress=None, provider="publicnode", discover=False
):
    if provider not in PROVIDERS:
        return 400, {"error": "请选择支持的主网节点。"}
    provider_name, url = PROVIDERS[provider]
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
        return 400, {"error": "请输入以 0x 开头的 42 位公开地址。"}
    if build and not local_executor():
        return 503, {"error": SETUP}
    if not READS.acquire(blocking=False):
        return 429, {"error": "主网查询繁忙，请稍后重试。"}
    profile = runtime.ReadProfile()
    try:
        with profile.stage("account"):
            stage = "主网账户读取"
            proofs = initial.ProofReader(progress)
            proofs.progress("正在固定主网区块，获取账户证明")
            snapshot = mainnet.capture(
                url, address, "finalized", [], None, partial(proofs, mainnet.rpc)
            )
            stage = "账户证明核验"
            row = mainnet.verified_alloc(snapshot)[address.lower()]
            header = snapshot["header"]
        extra = {"source": "MAINNET", "sourceChain": 1}
        if build:
            if progress:
                # Only announce facts already checked against this block's account leaf.
                _, known = account_record(address, row, header, provider_name, extra)
                summary = f"已核实 {known['kind']} · #{known['block']} · {known['eth']} ETH"
                proofs.progress = lambda message: progress(f"{summary}\n{message}")
            stage = "沙盒初始状态核验"

            def secured(state):
                save(dict(state, provider=provider_name))

            # The account leaf is already proven. A nonempty storage root cannot be
            # reconstructed from this address-only proof. Keep the identity result
            # separate from the much stronger claim that a sandbox was verified.
            storage_root = snapshot["proof"]["storageHash"]
            if storage_root.lower() != "0x" + BLANK_NODE_HASH.hex():
                extra["accountOnly"] = "账户自身包含存储，无法仅凭账户证明还原全部存储。"
            else:
                try:
                    extra["sandbox"] = initial.build(
                        url,
                        snapshot,
                        row,
                        secured if save else None,
                        proofs=proofs,
                        profile=profile,
                        discover=discover,
                    )
                except (initial.Incomplete, mainnet.RPCFailure) as exc:
                    if row["code"] == "0x":
                        raise
                    extra["accountOnly"] = "未能完成合约只读核验。" + initial.reason(exc)
            extra["readProfile"] = profile.summary()
            if "accountOnly" in extra:
                extra.update(storageRoot=storage_root, proofScope={address.lower(): []})

        return account_record(address, row, header, provider_name, extra)
    except runtime.Limit as exc:
        if not build:
            raise
        return exc.code, {"error": str(exc), "readProfile": profile.summary()}
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OSError,
        OverflowError,
    ) as exc:
        extra = {"readProfile": profile.summary()} if build else {}
        if str(exc).startswith("account absent"):
            return 404, {"error": "该区块未找到此账户，无法判断迁移条件。", **extra}
        return 502, {"error": stage + "失败 · " + initial.reason(exc), **extra}
    finally:
        READS.release()


SNAPSHOT_TTL = 600
RESULT_TTL = 60
REPORT_TTL = 300
MAX_SNAPSHOTS = 16
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_RESULT_BYTES = 2 * 1024 * 1024
MAX_OUTCOMES = 16
SNAPSHOTS_FULL = "快照暂存区已满，请稍后重试。"
LIVE_PATHS = ("/api/account", "/api/sandbox", "/api/rehearsal")
REPORT_PATHS = ("/api/rehearsal", "/api/demo")
CHECK_PATHS = (*LIVE_PATHS, "/api/conditional", "/api/sample", "/api/demo")


def report_error(path, headers):
    if headers.get("X-Assume-Authorization") != "yes":
        return "请先确认旧密钥授权仅为沙盒假设。"
    if "X-Guixu-Sample" in headers or "X-Guixu-Assets" in headers:
        return "账户预演不接受资产或样本参数。"
    if path == "/api/demo":
        if "X-Public-Address" in headers or "X-Guixu-Provider" in headers:
            return "离线样例无需提交地址或节点。"
    elif headers.get("X-Guixu-Consent") != "rpc":
        return "请先确认本次查询的数据去向。"
    elif not re.fullmatch("0x[0-9a-fA-F]{40}", headers.get("X-Public-Address", "")):
        return "请输入以 0x 开头的 42 位公开地址。"
    elif headers.get("X-Guixu-Provider") not in PROVIDERS:
        return "请选择支持的主网节点。"
    return None


def report_target(path, headers):
    if path == "/api/demo":
        return account_rehearsal.EXAMPLE_ADDRESS, "dRPC", None
    return headers["X-Public-Address"], *PROVIDERS[headers["X-Guixu-Provider"]]


def evaluate(path, headers, progress, frozen=None):
    """Evaluate a named operation without storing its output or any browser credentials."""
    saved = []
    if path in REPORT_PATHS:
        if error := report_error(path, headers):
            return 400, {"error": error}, None
        address, provider, url = report_target(path, headers)
        if not READS.acquire(blocking=False):
            return 429, {"error": "当前任务已满，请稍后重试。"}, None
        try:
            data = account_rehearsal.run(
                address, provider, url, progress or (lambda _: None), ready=local_executor()
            )
            return 200, data, None
        finally:
            READS.release()
    if path == "/api/conditional":
        if frozen is None:
            return 404, {"error": "快照已失效，请重新核对。"}, None
        data = (
            conditional.run(frozen, progress=progress) if progress else conditional.run(frozen)
        )
        return 200, statement.exact(data), None
    if path == "/api/sample":
        code, data = archived(headers.get("X-Guixu-Sample"), progress, saved.append)
    elif path in ("/api/account", "/api/sandbox"):
        scope = headers.get("X-Guixu-Assets", "basic")
        if scope not in ("basic", "extended"):
            return 400, {"error": "请选择支持的资产核验范围。"}, None
        code, data = read_account(
            headers.get("X-Public-Address", ""),
            build=path == "/api/sandbox",
            save=saved.append,
            progress=progress,
            provider=headers.get("X-Guixu-Provider", "publicnode"),
            discover=scope == "extended",
        )
    else:
        return 404, {}, None
    return code, data, saved[0] if code == 200 and saved else None


def principal(owner):
    # Invited users share a quota across tabs. Their results remain tab-specific.
    return owner[0] if isinstance(owner, tuple) else owner


class Service:
    """One set of job, time and storage limits for both web transports."""

    ttl = TTL

    def __init__(self, *, scope="local", evaluator=evaluate, live=None):
        if scope not in ("local", "preview", "invited"):
            raise ValueError("unknown service scope")
        self.lock = threading.Lock()
        self.last_access = time.monotonic()
        self.idle_seconds = 0
        self.jobs = {}
        self.files = {}
        self.snapshots = {}
        self.checks = {}
        self.outcomes = {}
        self.scope = scope
        self.pilot = scope != "local"
        self.execution_host = {"preview": "LOCAL_PREVIEW", "invited": "INVITED_SERVER"}.get(
            scope
        )
        self.recent = deque()
        self.stats = runtime.Stats()
        self.evaluate = evaluator
        self.live = scope != "invited" if live is None else live

    def asset(self, path):
        name, _ = ASSETS[path]
        body = (STATIC / name).read_bytes()
        if path == "/" and self.pilot:
            live = "yes" if self.live else "no"
            mode = f'<html data-host="{self.scope}" data-live="{live}" '
            body = body.replace(b"<html ", mode.encode(), 1)
        return body

    def active(self):
        return [o for o, j in self.jobs.values() if j["state"] == "running"] + [
            o for o, _ in self.checks
        ]

    def health(self):
        with self.lock:
            return {
                "service": "guixu",
                "engineReady": local_executor(),
                "active": len(self.active()),
                "capacity": MAX_ACTIVE,
                "ttl": self.ttl,
                "snapshotTtl": SNAPSHOT_TTL,
                "resultTtl": RESULT_TTL,
                "reportTtl": REPORT_TTL,
                "live": self.live,
                "scope": self.scope,
            }

    def admit(self, owner, op):
        """Called with lock held, together with reservation of a running slot."""
        active = self.active()
        subject = principal(owner)
        if subject in map(principal, active):
            error = "已有任务在运行，请等待本次任务完成。"
        elif len(active) >= MAX_ACTIVE:
            error = "当前任务已满，请稍后重试。"
        elif self.pilot and (
            len(self.recent) >= 60 or sum(p == subject for _, p in self.recent) >= 12
        ):
            error = "本分钟的任务额度已用完，请稍后重试。"
        else:
            if self.pilot:
                self.recent.append((time.monotonic(), subject))
            return None
        self.stats.finish(op, 429)
        return 429, {"error": error}

    def check(self, owner, path, headers, *, background=False):
        if path not in CHECK_PATHS:
            return 404, {}
        if (path == "/api/sample" and "X-Public-Address" in headers) or (
            path in LIVE_PATHS and "X-Guixu-Sample" in headers
        ):
            return 400, {"error": "请分开提交钱包地址和离线示例。"}
        if not self.live and path in LIVE_PATHS:
            return 403, {"error": "本次邀请测试只开放内置样本和测试账户。"}
        if path in REPORT_PATHS and (error := report_error(path, headers)):
            return 400, {"error": error}
        check_id = headers.get("X-Guixu-Check")
        if (background or check_id is not None) and not re.fullmatch(
            "[a-f0-9]{32}", check_id or ""
        ):
            return 400, {"error": "请求编号无效。"}
        key = (owner, check_id or secrets.token_hex(16))
        op = path.removeprefix("/api/")
        with self.lock:
            self.expire()
            if key in self.checks or key in self.outcomes:
                return 409, {"error": "本次核验已提交，请查看进度。"}
            previous = (
                [
                    k
                    for k, (_, (_, body)) in self.outcomes.items()
                    if k[0] == owner and "report" in body
                ]
                if background and path in REPORT_PATHS
                else []
            )
            if (
                background
                and len(self.outcomes) + len(self.checks) - len(previous) >= MAX_OUTCOMES
            ):
                self.stats.finish(op, 429)
                return 429, {"error": "结果暂存区已满，请稍后重试。"}
            if (
                path in ("/api/sandbox", "/api/sample")
                and len(self.snapshots) >= MAX_SNAPSHOTS
                and self.replaceable_snapshot(owner) is None
            ):
                self.stats.finish(op, 429)
                return 429, {"error": SNAPSHOTS_FULL}
            if rejected := self.admit(owner, op):
                return rejected
            for old in previous:
                del self.outcomes[old]
            self.checks[key] = "正在准备"
        if not background:
            return self._perform(key, path, headers, False)
        try:
            threading.Thread(
                target=self._perform, args=(key, path, headers, True), daemon=False
            ).start()
        except RuntimeError:
            with self.lock:
                self.checks.pop(key, None)
            self.stats.finish(op, 503)
            return 503, {"error": "本次任务未启动，请稍后重试。"}
        return 202, {"stage": "正在准备"}

    def _perform(self, key, path, headers, background):
        def progress(stage):
            with self.lock:
                self.checks[key] = stage

        owner, _ = key
        op = path.removeprefix("/api/")
        code, data = 500, {"error": "本次核验未完成，请稍后重试。"}
        meter = runtime.Meter(seconds=runtime.SECONDS[op])
        try:
            with meter:
                if path == "/api/conditional":
                    code, data = self.rehearse(owner, headers, progress)
                    saved = None
                else:
                    code, data, saved = self.evaluate(path, headers, progress)
                # Keep the finished stages when the reader already reported a timeout.
                if code != 504:
                    meter.remaining()
                if self.scope == "invited" and code == 503 and data.get("error") == SETUP:
                    data = {"error": "测试服务器的执行器不可用，请稍后重试。"}
                if len(json.dumps(data).encode()) > MAX_RESULT_BYTES:
                    raise runtime.Limit(503, "报告过大，请缩小核验范围。")
                if code == 200 and saved:
                    data["snapshot"] = self.store_snapshot(owner, saved)
        except runtime.Limit as exc:
            code, data = exc.code, {"error": str(exc)}
        except Exception:
            code, data = 500, {"error": "本次核验未完成，请稍后重试。"}
        finally:
            measured = code
            if path in REPORT_PATHS and (code == 422 or code >= 500):
                # An accepted task may have died before delivering evidence.
                # Present an unknown verdict, but keep the real error in counters.
                data = account_rehearsal.interrupted(*report_target(path, headers), code)
                code = 200
            if self.pilot and code == 200:
                data["executionHost"] = self.execution_host
            with self.lock:
                self.checks.pop(key, None)
                if background:
                    ttl = REPORT_TTL if path in REPORT_PATHS and code == 200 else RESULT_TTL
                    self.outcomes[key] = (time.monotonic() + ttl, (code, data))
            self.stats.finish(op, measured, meter.usage())
        return code, data

    def outcome(self, owner, check_id, *, evidence=False):
        key = (owner, check_id)
        with self.lock:
            self.expire()
            if key in self.checks and not evidence:
                return 202, {"stage": self.checks[key]}
            if key in self.outcomes:
                code, data = self.outcomes[key][1]
                if evidence:
                    if code == 200 and "raw" in data:
                        return 200, {"report": data["report"], **data["raw"]}
                    return 404, {"error": "没有可导出的完整证据。"}
                if "report" in data:
                    return code, {k: v for k, v in data.items() if k != "raw"} | {
                        "hasEvidence": "raw" in data
                    }
                return code, data
            return 404, {"error": "未找到结果或已过期，请重新核对。"}

    def clear(self, owner):
        with self.lock:
            self.expire()
            if owner in self.active():
                return 409, {"error": "本页仍有任务运行，请在任务结束后清除。"}
            for k, (user, *_) in list(self.snapshots.items()):
                if user == owner:
                    del self.snapshots[k]
            for key in list(self.outcomes):
                if key[0] == owner:
                    del self.outcomes[key]
            for k, (user, _) in list(self.jobs.items()):
                if user == owner:
                    del self.jobs[k]
                    self.files.pop(k, None)
            return 200, {"cleared": True}

    def service_actions(self):
        with self.lock:
            self.expire()

    def idle(self):
        with self.lock:
            return bool(
                self.idle_seconds
                and not self.jobs
                and not self.checks
                and not self.snapshots
                and not self.outcomes
                and time.monotonic() - self.last_access >= self.idle_seconds
            )

    def replaceable_snapshot(self, owner):
        # Prefer the oldest snapshot of this tab. Never discard another invitation's data.
        for key, (user, *_) in self.snapshots.items():
            if user == owner:
                return key
        return None if self.pilot else next(iter(self.snapshots), None)

    def store_snapshot(self, owner, state):
        payload = json.dumps(state)
        if len(payload.encode()) > MAX_SNAPSHOT_BYTES:
            raise runtime.Limit(503, "快照超过容量限制，请缩小查询范围。")
        key = secrets.token_hex(24)
        with self.lock:
            self.expire()
            if len(self.snapshots) >= MAX_SNAPSHOTS:
                old = self.replaceable_snapshot(owner)
                if old is None:
                    raise runtime.Limit(429, SNAPSHOTS_FULL)
                del self.snapshots[old]
            self.snapshots[key] = (owner, time.monotonic() + SNAPSHOT_TTL, payload)
        return key

    def rehearse(self, owner, headers, progress=None):
        if headers.get("X-Assume-Authorization") != "yes":
            return 400, {"error": "需明确同意仅在沙盒假设旧密钥授权。"}
        with self.lock:
            self.expire()
            record = self.snapshots.get(headers.get("X-Snapshot"))
            if not record or record[0] != owner:
                return 404, {"error": "快照已失效，请重新核对。"}
            frozen = json.loads(record[2])
            if (
                headers.get("X-Public-Address") != frozen["address"]
                or headers.get("X-Block-Hash") != frozen["header"]["hash"]
            ):
                return 409, {"error": "快照地址或区块不一致。"}
        if not READS.acquire(blocking=False):
            return 429, {"error": "本机繁忙，请稍后重试。"}
        try:
            code, result, _ = self.evaluate("/api/conditional", headers, progress, frozen)
            with self.lock:
                self.expire()
                if self.snapshots.get(headers.get("X-Snapshot")) is not record:
                    return 404, {"error": "预演期间快照已失效，请重新核对。"}

            return code, result
        except runtime.Limit:
            raise
        except ValueError as exc:
            reason = {
                "missing or changed dependency": "依赖缺失或只读结果变化",
                "initial state mismatch": "初始状态不一致",
                "rollback not confirmed": "未能确认回滚",
                "plain EOA required": "仅支持无代码且空存储的账户",
            }.get(str(exc), "交易、回执或状态校验失败")
            return 422, {"error": reason + "，未确认预演结果。"}
        except Exception:
            return 422, {
                "error": "预演未通过。快照、依赖、执行器或交易状态核验失败，请重新核对。"
            }
        finally:
            READS.release()

    def expire(self):
        cutoff = time.monotonic()
        while self.recent and self.recent[0][0] <= cutoff - 60:
            self.recent.popleft()
        for key, (deadline, _) in list(self.outcomes.items()):
            if deadline <= cutoff:
                del self.outcomes[key]
        for key, (_, deadline, _) in list(self.snapshots.items()):
            if deadline <= time.monotonic():
                del self.snapshots[key]
        now = time.time()
        for key, (_, job) in list(self.jobs.items()):
            if job.get("expires", float("inf")) <= now:
                del self.jobs[key]
                self.files.pop(key, None)

    def submit(self, owner):
        with self.lock:
            self.expire()
            if len(self.jobs) >= MAX_JOBS:
                self.stats.finish("jobs", 429)
                return 429, {"error": "任务记录已满，请稍后重试。"}
            if rejected := self.admit(owner, "jobs"):
                return rejected
            key = secrets.token_hex(16)
            job = {"state": "running", "id": key, "started": time.time(), "step": "setup"}
            self.jobs[key] = (owner, job)
            try:
                threading.Thread(target=self.execute, args=(job,), daemon=False).start()
            except RuntimeError:
                self.jobs.pop(key, None)
                self.stats.finish("jobs", 503)
                return 503, {"error": "任务未启动，请稍后重试。"}
            return 202, job.copy()

    def execute(self, job):
        def progress(step, address):
            with self.lock:
                job.update(step=step, address=address)

        files = None
        meter = runtime.Meter(seconds=runtime.SECONDS["jobs"])
        code = 500
        try:
            report = migration.run(None, progress=progress)
            progress("report", report["address"])
            if self.pilot:
                report["executionHost"] = self.execution_host
            files = {
                "migration.json": json.dumps(report, indent=2).encode(),
                "report.html": reports.write_local(None, report).encode(),
            }
            code = 200
            result = {"state": "passed", "summary": reports.local_summary(report)}
        except subprocess.TimeoutExpired:
            code = 504
            result = {"state": "failed", "error": "执行超时，本次预演已停止。请重新预演。"}
        except Exception as exc:
            # Never forward stderr, subprocess arguments or a partially validated report.
            message = "执行中断，未生成通过报告。请检查本地执行环境后重试。"
            if job["step"] == "setup":
                message = "无法启动执行器，请检查本机 EELS 安装和版本后重试。"
            elif isinstance(exc, ValueError):
                name = str(exc).partition(":")[0]
                if name in migration.STEPS:
                    progress(name, job["address"])
                    message = "该步骤的执行结果未通过核验，未生成成功报告。"
            if self.scope == "invited":
                message = "测试服务器未能完成预演，未生成通过报告。请稍后重试。"
            result = {"state": "failed", "error": message}
        self.stats.finish("jobs", code, meter.usage())
        with self.lock:
            if result["state"] == "passed":
                self.files[job["id"]] = files
            job.update(**result, expires=time.time() + self.ttl)

    def lookup(self, owner, path):
        with self.lock:
            self.expire()
            if path == "/api/jobs":
                return 200, [j.copy() for o, j in reversed(self.jobs.values()) if o == owner]
            match = ROUTE.fullmatch(path)
            if not match:
                return 404, {}
            key, filename = match.groups()
            if key not in self.jobs or self.jobs[key][0] != owner:
                return 404, {"error": "找不到这次预演，报告可能已过期。"}
            if not filename:
                return 200, self.jobs[key][1].copy()
            if key not in self.files:
                return 409, {"error": "本次预演尚无可下载报告。"}
            return 200, self.files[key][filename]


class Server(Service, ThreadingHTTPServer):
    def __init__(self, port=8765, *, preview=False):
        if preview:
            from . import web_worker

            Service.__init__(self, scope="preview", evaluator=web_worker.run)
        else:
            Service.__init__(self)
        ThreadingHTTPServer.__init__(self, ("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    # Close connections after each request and never log URLs, headers or evidence.
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, code, data, mime="application/json", filename=None):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        app = self.server
        if (
            self.headers.get("Host") != app.origin.removeprefix("http://")
            or self.headers.get("Origin", app.origin) != app.origin
        ):
            return self.reply(403, {})
        app.last_access = time.monotonic()
        if self.command == "GET":
            if self.path in ASSETS:
                return self.reply(200, app.asset(self.path), ASSETS[self.path][1])
            if self.path == "/api/health":
                return self.reply(200, app.health())
        owner = self.headers.get("X-Guixu-Session", "")
        if not re.fullmatch("[a-f0-9]{64}", owner):
            return self.reply(403, {})
        if self.command == "GET" and self.path == "/api/metrics":
            return self.reply(200, app.stats.snapshot())
        if self.command == "GET" and self.path in ("/api/outcome", "/api/evidence"):
            return self.reply(
                *app.outcome(
                    owner,
                    self.headers.get("X-Guixu-Check"),
                    evidence=self.path == "/api/evidence",
                )
            )
        if self.command == "GET" and self.path == "/api/progress":
            with app.lock:
                stage = app.checks.get((owner, self.headers.get("X-Guixu-Check")))
            return self.reply(200, {"stage": stage}) if stage else self.reply(404, {})
        if self.command == "POST":
            if (
                self.path in (*CHECK_PATHS, "/api/clear")
                and self.headers.get("Content-Length", "0") == "0"
                and "Transfer-Encoding" not in self.headers
            ):
                if self.path == "/api/clear":
                    return self.reply(*app.clear(owner))
                if (
                    app.pilot
                    and self.path in LIVE_PATHS
                    and self.headers.get("X-Guixu-Consent") != "rpc"
                ):
                    return self.reply(400, {"error": "请先确认本次查询的数据去向。"})
                return self.reply(
                    *app.check(
                        owner,
                        self.path,
                        self.headers,
                        background=app.pilot or self.path in REPORT_PATHS,
                    )
                )
            if (
                self.path != "/api/jobs"
                or self.headers.get("Content-Length", "0") != "0"
                or "Transfer-Encoding" in self.headers
            ):
                return self.reply(400, {})
            return self.reply(*app.submit(owner))
        code, data = app.lookup(owner, self.path)
        if isinstance(data, bytes):
            filename = self.path.rsplit("/", 1)[1]
            mime = "text/html" if filename.endswith(".html") else "application/json"
            return self.reply(code, data, mime, filename)
        return self.reply(code, data)

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, help="default 8765, or 8788 for --preview")
    parser.add_argument(
        "--preview",
        action="store_true",
        help="loopback pilot UI, consent required per mainnet lookup, no Access",
    )
    parser.add_argument("--open", action="store_true")
    parser.add_argument(
        "--idle-minutes", type=int, default=0, help="exit after inactivity, 0 disables"
    )
    args = parser.parse_args()
    port = args.port if args.port is not None else (8788 if args.preview else 8765)
    with Server(port, preview=args.preview) as app:
        print(f"归墟 · {app.origin}/", flush=True)
        if args.open:
            webbrowser.open(app.origin + "/")
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        try:
            app.idle_seconds = max(0, args.idle_minutes) * 60
            app.timeout = 0.5
            while not app.idle():
                app.handle_request()
                app.service_actions()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
