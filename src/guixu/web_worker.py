"""Short-lived worker for checks behind an authenticated gateway, never an HTTP endpoint."""

import json
import os
import signal
import subprocess
import sys
import threading
import time

from . import runtime, web


def fields(path, headers):
    if path == "/api/conditional":
        return {}
    if path in web.REPORT_PATHS:
        names = (
            "X-Public-Address",
            "X-Guixu-Provider",
            "X-Guixu-Consent",
            "X-Assume-Authorization",
        )
        return {name: headers[name] for name in names if name in headers}
    names = (
        ("X-Guixu-Sample",)
        if path == "/api/sample"
        else ("X-Public-Address", "X-Guixu-Provider", "X-Guixu-Assets")
    )
    return {name: headers[name] for name in names if name in headers}


def run(path, headers, progress, frozen=None):
    """Pass only the selected operation on stdin and bound the entire EELS process group."""
    meter = runtime.CURRENT.get()
    if path not in web.CHECK_PATHS or meter is None:
        raise ValueError("invalid worker invocation")
    payload = json.dumps([path, fields(path, headers), frozen]).encode()
    expired = threading.Event()
    with subprocess.Popen(
        [sys.executable, "-I", "-m", "guixu.web_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as proc:
        # A killed child cannot send its final counters. Treat partial RPC usage as unknown.
        meter.incomplete = path in web.LIVE_PATHS

        def terminate():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        def timeout():
            expired.set()
            terminate()

        timer = threading.Timer(max(0, meter.deadline - time.monotonic()), timeout)
        timer.start()
        result = None
        try:
            with proc.stdin:
                proc.stdin.write(payload)
            cap = web.MAX_SNAPSHOT_BYTES + web.MAX_RESULT_BYTES + 1024
            while line := proc.stdout.readline(cap + 1):
                if len(line) > cap:
                    raise runtime.Limit(503, "报告或快照超过容量限制，请缩小查询范围。")
                message = json.loads(line)
                meter.calls = message["rpcCalls"]
                meter.received = message["rpcBytes"]
                if "stage" in message:
                    if progress:
                        progress(message["stage"])
                else:
                    result = message["result"]
            code = proc.wait()
        except BaseException:
            terminate()
            if not expired.is_set():
                raise
        finally:
            timer.cancel()
            timer.join()
        if expired.is_set():
            raise runtime.Limit(504, "本次任务已超时，请重试或缩小查询范围。")
        if code or not result:
            raise ValueError("worker did not finish")
        meter.incomplete = False
        return result


def main():
    path, headers, frozen = json.load(sys.stdin)
    if path not in web.CHECK_PATHS:
        raise SystemExit(2)

    def stage(text):
        print(json.dumps({"stage": text, **meter.usage()}), flush=True)

    with runtime.Meter(seconds=runtime.SECONDS[path.removeprefix("/api/")]) as meter:
        try:
            result = web.evaluate(path, headers, stage, frozen)
        except runtime.Limit as exc:
            result = (exc.code, {"error": str(exc)}, None)
        except Exception:
            result = (422, {"error": "快照、回执或执行状态未通过核对，请重新核验。"}, None)
        print(json.dumps({"result": result, **meter.usage()}), flush=True)


if __name__ == "__main__":
    main()
