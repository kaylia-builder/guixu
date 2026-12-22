"""Pilot checks run with an independent wall deadline in a new process group."""

import json
import threading

from guixu import runtime, web, web_worker


def test_input_only_contains_parameters_needed_for_this_operation():
    headers = {
        "X-Public-Address": "a",
        "X-Guixu-Assets": "basic",
        "X-Guixu-Provider": "drpc",
        "X-Guixu-Sample": "core",
        "X-Guixu-Check": "request",
        "X-Guixu-Session": "private",
        "X-Snapshot": "handle",
        "X-Block-Hash": "hash",
    }
    assert web_worker.fields("/api/conditional", headers) == {}
    assert web_worker.fields("/api/sample", headers) == {"X-Guixu-Sample": "core"}
    data = web_worker.fields("/api/sandbox", headers)
    assert sorted(data) == ["X-Guixu-Assets", "X-Guixu-Provider", "X-Public-Address"]
    assert "private" not in json.dumps(data)


def test_isolated_error_only_contains_a_public_diagnostic():
    with runtime.Meter() as meter:
        code, response, snapshot = web_worker.run(
            "/api/sample", {"X-Guixu-Sample": "invalid"}, None
        )
    assert code == 400 and "内置" in response["error"]
    assert snapshot is None and meter.calls == 0


def test_hard_timeout_returns_capacity_and_never_saves_results(monkeypatch):
    monkeypatch.setitem(runtime.SECONDS, "sample", 0.005)
    app = web.Service(evaluator=web_worker.run)
    code, data = app.check("tab", "/api/sample", {"X-Guixu-Sample": "core"})
    assert code == 504 and "超时" in data["error"]
    assert app.health()["active"] == 0 and not app.snapshots
    assert app.stats.snapshot()["sample"]["timeout"] == 1
    monkeypatch.setitem(runtime.SECONDS, "account", 0.005)
    assert app.check("tab", "/api/account", {})[0] == 504
    assert app.stats.snapshot()["account"]["incomplete"] == 1


def test_independent_public_sample_worker_and_rehearsal(pinned_eels):
    app = web.Service(evaluator=web_worker.run)
    status, sample = app.check("tab", "/api/sample", {"X-Guixu-Sample": "erc721"})
    assert status == 200, sample
    headers = {
        "X-Snapshot": sample["snapshot"],
        "X-Block-Hash": sample["hash"],
        "X-Public-Address": sample["address"],
        "X-Assume-Authorization": "yes",
    }
    assert app.check("another tab", "/api/conditional", headers)[0] == 404
    status, data = app.check("tab", "/api/conditional", headers)
    assert status == 200 and data["migration"]["status"] == "SUCCESS"
    assert data["review"]["overview"]["failures"] == 0
    assert app.stats.snapshot()["sample"]["rpcCalls"] == 0
    assert app.stats.snapshot()["conditional"]["ok"] == 1
    assert "snapshot" not in data


def test_revoked_snapshot_is_not_returned_after_worker_completion():
    started, done = threading.Event(), threading.Event()

    def evaluate(*args):
        started.set()
        done.wait(3)
        return 200, {"private": 1}, None

    app = web.Service(evaluator=evaluate)
    key = app.store_snapshot("tab", {"header": {"hash": "h"}, "address": "a"})
    headers = {
        "X-Snapshot": key,
        "X-Block-Hash": "h",
        "X-Public-Address": "a",
        "X-Assume-Authorization": "yes",
    }
    responses = []
    task = threading.Thread(
        target=lambda: responses.append(app.check("tab", "/api/conditional", headers))
    )
    task.start()
    try:
        assert started.wait(2)
        with app.lock:
            app.snapshots.pop(key)
    finally:
        done.set()
        task.join(5)
    assert responses[0][0] == 404
    assert "private" not in str(responses)
