"""Web lifecycle shared by loopback and the invited pilot."""

import json
import threading
import time

import pytest

from guixu import migration, web


def test_mixed_workload_shares_capacity_and_identity(monkeypatch):
    app = web.Service()
    release = threading.Event()
    entered = threading.Event()
    a, b = ("member1", "a"), ("member2", "b")

    def account(*args, **kwargs):
        entered.set()
        release.wait(5)
        return 502, {"error": "synthetic"}

    def simulate(*args, **kwargs):
        release.wait(5)
        raise ValueError

    monkeypatch.setattr(web, "read_account", account)
    monkeypatch.setattr(migration, "run", simulate)
    task = threading.Thread(target=app.check, args=(a, "/api/account", {}))
    task.start()
    try:
        assert entered.wait(2)
        assert app.submit(("member1", "tab2"))[0] == 429
        assert app.submit(b)[0] == 202
        assert app.health()["active"] == 2
        assert app.check("third", "/api/sample", {})[0] == 429
        assert app.submit("third")[0] == 429
        assert app.clear(a)[0] == 409
        assert app.clear(b)[0] == 409
    finally:
        release.set()
        task.join(5)
    assert not app.checks
    assert app.stats.snapshot()["account"]["errors"] == 1


def test_clear_is_scoped_and_removes_in_memory_artifacts_only():
    app = web.Service()
    a, b = ("alice", "tab"), ("bob", "tab")
    for owner in (a, b):
        key = owner[0]
        app.store_snapshot(owner, {"address": key})
        app.jobs[key] = (owner, {"state": "passed"})
        app.files[key] = {"migration.json": b"proof"}
        app.outcomes[(owner, key)] = (time.monotonic() + 60, (200, {"ok": True}))
    assert app.clear(a)[0] == 200
    assert app.clear(a)[0] == 200
    assert list(app.jobs) == list(app.files) == ["bob"]
    assert list(app.outcomes) == [(b, "bob")]
    assert [x[0] for x in app.snapshots.values()] == [b]
    assert "alice" not in json.dumps(app.stats.snapshot())
    assert app.clear(b)[0] == 200
    assert not (app.jobs or app.files or app.snapshots or app.outcomes)


def test_check_ticket_progress_and_expiry_are_session_bound(monkeypatch):
    app = web.Service()
    started, release = threading.Event(), threading.Event()
    owner = ("alice", "first")
    check = "1" * 32
    headers = {"X-Guixu-Check": check}

    def work(*args, progress, **kwargs):
        progress("工作中")
        started.set()
        release.wait(4)
        return 200, {"value": 1}

    monkeypatch.setattr(web, "read_account", work)
    assert app.check(owner, "/api/account", {}, background=True)[0] == 400
    try:
        assert app.check(owner, "/api/account", headers, background=True)[0] == 202
        assert started.wait(2)
        assert app.outcome(owner, check) == (202, {"stage": "工作中"})
        assert app.outcome(("alice", "new"), check)[0] == 404
        assert app.outcome(("bob", "first"), check)[0] == 404
    finally:
        release.set()
    for _ in range(100):
        if app.outcome(owner, check)[0] != 202:
            break
        time.sleep(0.01)
    assert app.outcome(owner, check) == (200, {"value": 1})
    assert app.health()["active"] == 0
    assert app.check(owner, "/api/account", headers, background=True)[0] == 409
    app.outcomes[(owner, check)] = (0, (200, {"value": 1}))
    app.service_actions()
    assert app.outcome(owner, check)[0] == 404
    assert not app.outcomes


def test_fixed_request_window_is_per_identity_and_global(monkeypatch):
    app = web.Service(scope="invited", live=True)
    monkeypatch.setattr(web, "read_account", lambda *a, **kw: (200, {}))
    for i in range(12):
        assert app.check(("alice", str(i)), "/api/account", {})[0] == 200
    assert app.check(("alice", "new"), "/api/account", {})[0] == 429
    app.clear(("alice", "new"))
    assert app.submit(("alice", "new"))[0] == 429
    for i in range(48):
        assert app.check(("another" + str(i), "tab"), "/api/account", {})[0] == 200
    assert app.check(("member", "tab"), "/api/account", {})[0] == 429
    assert len(app.recent) == 60
    later = time.monotonic() + 61
    monkeypatch.setattr(time, "monotonic", lambda: later)
    assert app.check(("alice", "tab"), "/api/account", {})[0] == 200
    assert len(app.recent) == 1


def test_idle_waits_for_active_snapshot():
    app = web.Service()
    app.idle_seconds = 1
    app.last_access = time.monotonic() - 10
    key = app.store_snapshot("a", {"address": "public"})
    assert not app.idle()
    app.snapshots[key] = ("a", 0, "expired")
    app.service_actions()
    assert app.idle()


def test_too_large_snapshot_does_not_displace_accepted_snapshot(monkeypatch):
    app = web.Service()
    key = app.store_snapshot("a", {"address": "public"})
    monkeypatch.setattr(web, "MAX_SNAPSHOT_BYTES", 32)
    with pytest.raises(web.runtime.Limit):
        app.store_snapshot("a", {"address": "a" * 50})
    assert list(app.snapshots) == [key]


def test_invited_snapshot_pressure_never_evicts_another_member(monkeypatch):
    monkeypatch.setattr(web, "MAX_SNAPSHOTS", 2)
    app = web.Service(scope="invited")
    first = app.store_snapshot(("alice", "first"), {"address": "a"})
    second = app.store_snapshot(("bob", "first"), {"address": "b"})
    new = app.store_snapshot(("bob", "first"), {"address": "c"})
    assert first in app.snapshots and new in app.snapshots and second not in app.snapshots
    with pytest.raises(web.runtime.Limit) as error:
        app.store_snapshot(("charlie", "first"), {"address": "d"})
    assert error.value.code == 429
    assert list(app.snapshots) == [first, new]
    app.evaluate = lambda *a: pytest.fail("full buffer must not start real work")
    assert app.check(("charlie", "first"), "/api/sample", {})[0] == 429


def test_unread_outcomes_never_grow_unbounded(monkeypatch):
    monkeypatch.setattr(web, "MAX_OUTCOMES", 1)
    app = web.Service(scope="invited")
    app.outcomes[(("alice", "old"), "a" * 32)] = (time.monotonic() + 1, (200, {}))
    app.evaluate = lambda *a: pytest.fail("no space for results")
    assert (
        app.check(
            ("bob", "first"), "/api/sample", {"X-Guixu-Check": "b" * 32}, background=True
        )[0]
        == 429
    )
    assert app.stats.snapshot()["sample"]["busy"] == 1
    assert not app.checks


def test_preview_is_live_and_invited_operator_can_disable_rpc():
    with pytest.raises(ValueError):
        web.Service(scope="unknown")
    assert web.Service(scope="preview").health()["live"] is True
    for service in (web.Service(scope="preview", live=False), web.Service(scope="invited")):
        assert service.health()["live"] is False
        assert service.check("example", "/api/sandbox", {})[0] == 403
    assert web.Service().health()["live"] is True


def test_missing_remote_engine_does_not_ask_invitees_to_install_a_local_tool():
    app = web.Service(
        scope="invited", evaluator=lambda *args: (503, {"error": web.SETUP}, None)
    )
    code, result = app.check("user", "/api/sample", {"X-Guixu-Sample": "erc721"})
    assert code == 503 and "测试服务器" in result["error"]
    assert "setup_eels" not in result["error"]


def test_overlong_result_does_not_create_a_snapshot(monkeypatch):
    app = web.Service(
        scope="invited",
        evaluator=lambda *args: (200, {"value": "x" * 1024}, {"address": "example"}),
    )
    monkeypatch.setattr(web, "MAX_RESULT_BYTES", 512)
    code, result = app.check("user", "/api/sample", {"X-Guixu-Sample": "erc721"})
    assert code == 503 and "value" not in result and "报告过大" in result["error"]
    assert not app.snapshots
