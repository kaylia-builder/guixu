"""Bounded per-operation work and anonymous, process-local web statistics."""

import time
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from threading import Lock

CURRENT = ContextVar("web_meter", default=None)
READ_STAGE = ContextVar("read_stage", default=None)
PROOF_RETRY = ContextVar("proof_retry", default=False)
SECONDS = {
    "account": 90,
    "sandbox": 450,
    "sample": 55,
    "conditional": 165,
    "jobs": 240,
    "rehearsal": 180,
    "demo": 90,
}
ROUTES = tuple(SECONDS)
MAX_RPC_CALLS = 512
MAX_RPC_BYTES = 16 * 1024 * 1024
MAX_RESPONSE = 2 * 1024 * 1024


class Limit(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ReadProfile:
    """One read operation. Parallel readers inherit the active stage via copy_context."""

    def __init__(self):
        self.stages = {}
        self.lock = Lock()

    @contextmanager
    def stage(self, name):
        row = {
            "rpcCalls": 0,
            "rpcFailures": 0,
            "rpcRetries": 0,
            "rpcReverts": 0,
            "failed": True,
        }
        self.stages[name] = row
        token = READ_STAGE.set((self.lock, row))
        start = time.monotonic()
        try:
            yield row
            row["failed"] = False
        finally:
            READ_STAGE.reset(token)
            row["elapsedMs"] = round((time.monotonic() - start) * 1000)

    def summary(self):
        # The initial account read precedes the wait for the asset report.
        later = [name for name in self.stages if name != "account"]
        slowest = max(later, key=lambda k: self.stages[k]["elapsedMs"], default=None)
        return {"stages": self.stages, "slowestStage": slowest}


class Meter:
    """Shared by parallel RPC readers within one job, never across accounts."""

    def __init__(self, seconds=450, max_calls=MAX_RPC_CALLS, max_bytes=MAX_RPC_BYTES):
        self.start = time.monotonic()
        self.deadline = self.start + seconds
        self.max_calls, self.max_bytes = max_calls, max_bytes
        self.calls = self.received = 0
        self.incomplete = False
        self.lock = Lock()

    def __enter__(self):
        self.token = CURRENT.set(self)
        return self

    def __exit__(self, *args):
        CURRENT.reset(self.token)

    def remaining(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Limit(504, "本次任务已超时，请重试或缩小查询范围。")
        return left

    def begin_call(self):
        with self.lock:
            self.remaining()
            if self.calls >= self.max_calls or self.received >= self.max_bytes:
                raise Limit(503, "已达到单次查询上限，请关闭自动发现后重新核对。")
            self.calls += 1
            return min(MAX_RESPONSE, self.max_bytes - self.received)

    def add_bytes(self, n):
        with self.lock:
            self.received += n
            if n > MAX_RESPONSE or self.received > self.max_bytes:
                raise Limit(503, "节点返回的数据超出上限，请缩小查询范围。")
            self.remaining()

    def usage(self):
        return {
            "elapsedMs": round((time.monotonic() - self.start) * 1000),
            "rpcCalls": self.calls,
            "rpcBytes": self.received,
            "incomplete": int(self.incomplete),
        }


def estimate(usage, *, per_hour=None, per_thousand=None):
    """Single occupied worker and RPC traffic, excluding fixed fees and egress."""
    for rate in (per_hour, per_thousand):
        if rate is not None and (not rate.is_finite() or rate < 0):
            raise ValueError("rates must be finite and nonnegative")
    if (
        usage.get("incomplete")
        or per_hour is None
        or (usage["rpcCalls"] and per_thousand is None)
    ):
        return None
    compute = Decimal(usage["elapsedMs"]) * per_hour / 3_600_000
    return compute + Decimal(usage["rpcCalls"]) * (per_thousand or 0) / 1000


class Stats:
    """Fixed labels only. No task IDs, addresses, user IDs, URLs or event payloads."""

    def __init__(self):
        self.lock = Lock()
        self.data = {
            op: dict.fromkeys(
                (
                    "total",
                    "ok",
                    "busy",
                    "timeout",
                    "errors",
                    "elapsedMs",
                    "rpcCalls",
                    "rpcBytes",
                    "incomplete",
                ),
                0,
            )
            for op in ROUTES
        }

    def finish(self, op, code, usage=None):
        if op not in self.data:
            raise ValueError("unknown metric")
        status = (
            "ok" if 200 <= code < 300 else {429: "busy", 504: "timeout"}.get(code, "errors")
        )
        with self.lock:
            counters = self.data[op]
            counters["total"] += 1
            counters[status] += 1
            for name in ("elapsedMs", "rpcCalls", "rpcBytes", "incomplete"):
                counters[name] += (usage or {}).get(name, 0)

    def snapshot(self):
        with self.lock:
            return {k: dict(v) for k, v in self.data.items()}
