"""Local browser contract, including a real EELS run and independent clients."""

import base64
import json
import re
import secrets
import subprocess
import threading
import time
from http.client import HTTPConnection
from pathlib import Path

import pytest

from guixu import migration

EELS = Path(".guixu/eels/.venv/bin/ethereum-spec-evm")
requires_engine = pytest.mark.skipif(not EELS.is_file(), reason="requires pinned EELS")


@pytest.fixture
def server():
    from guixu.web import Server

    with Server(0) as app:
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            yield app
        finally:
            app.shutdown()
            thread.join()


def request(server, owner, path="/api/jobs", method="GET", **headers):
    conn = HTTPConnection(*server.server_address, timeout=5)
    headers.setdefault("Origin", f"http://127.0.0.1:{server.server_port}")
    headers["X-Guixu-Session"] = owner
    conn.request(method, path, headers=headers)
    response = conn.getresponse()
    body = response.read()
    conn.close()
    assert response.getheader("Cache-Control") == "no-store"
    return response.status, body


def poll(server, owner, path):
    states = []
    start = time.monotonic()
    while time.monotonic() - start < 150:
        code, data = request(server, owner, path)
        assert code == 200
        states.append(json.loads(data))
        if states[-1]["state"] != "running":
            return states
        time.sleep(0.08)
    pytest.fail("job did not settle")


@requires_engine
def test_web_tracks_real_steps_and_downloads_only_its_own_account(server):
    owner, other = secrets.token_hex(32), secrets.token_hex(32)
    status, body = request(server, owner, method="POST")
    assert status == 202
    path = "/api/jobs/" + json.loads(body)["id"]
    assert request(server, owner, path + "/report.html")[0] == 409
    states = poll(server, owner, path)
    final = states[-1]
    assert final["state"] == "passed"
    assert len({s["step"] for s in states}) >= 3
    assert any(s.get("address") == final["address"] for s in states[:-1])
    assert json.loads(request(server, other)[1]) == []
    for suffix in ["", "/report.html", "/migration.json"]:
        assert request(server, other, path + suffix)[0] == 404
    raw = request(server, owner, path + "/migration.json")[1]
    report = json.loads(raw)
    migration.validate(report)
    assert final["address"] == report["address"]
    assert final["summary"]["received"] == "0.01"
    assert final["summary"]["total"] == "0.02"
    html = request(server, owner, path + "/report.html")[1].decode()
    assert report["address"] in html
    embedded = re.search('data:application/json;base64,([^"]+)', html)
    assert json.loads(base64.b64decode(embedded[1])) == report
    for field in (b"secretKey", b"secret_key", b"seed", owner.encode()):
        assert field not in raw and field not in body
    assert request(server, other, "/api/clear", "POST")[0] == 200
    assert request(server, owner, path)[0] == 200
    assert request(server, owner, "/api/clear", "POST") == (200, b'{"cleared": true}')
    assert request(server, owner, path + "/migration.json")[0] == 404
    assert request(server, owner, path + "/report.html")[0] == 404
    assert json.loads(request(server, owner)[1]) == []


def test_local_metrics_and_explicit_clear(server):
    owner = secrets.token_hex(32)
    assert request(server, "", "/api/metrics")[0] == 403
    assert request(server, "", "/api/clear", "POST")[0] == 403
    key = server.store_snapshot(owner, {"address": "example"})
    assert request(server, owner, "/api/clear")[0] == 404
    assert key in server.snapshots
    assert request(server, owner, "/api/sample", "POST")[0] == 400
    status, data = request(server, owner, "/api/metrics")
    assert status == 200 and json.loads(data)["sample"]["errors"] == 1
    for private in (b"example", owner.encode(), key.encode()):
        assert private not in data
    assert request(server, owner, "/api/clear", "POST")[0] == 200
    assert not server.snapshots


def test_preview_checks_user_address_only_with_consent_and_uses_tickets():
    from guixu import web

    with web.Server(0, preview=True) as app:
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            assert app.server_address[0] == "127.0.0.1"
            owner = secrets.token_hex(32)
            home = request(app, owner, "/")[1]
            assert b'data-host="preview"' in home and b'data-live="yes"' in home
            health = json.loads(request(app, owner, "/api/health")[1])
            assert health["scope"] == "preview" and health["live"]
            address = "0x" + "42" * 20
            headers = {
                "X-Guixu-Check": secrets.token_hex(16),
                "X-Public-Address": address,
                "X-Guixu-Provider": "drpc",
                "X-Guixu-Assets": "extended",
            }
            for route in ("/api/sandbox", "/api/account"):
                status, raw = request(app, owner, route, "POST", **headers)
                assert status == 400 and "确认" in json.loads(raw)["error"]
            assert not app.checks and not app.outcomes

            def read(path, fields, progress):
                assert path == "/api/sandbox"
                assert fields["X-Guixu-Provider"] == "drpc"
                assert fields["X-Guixu-Assets"] == "extended"
                return 200, {"address": fields["X-Public-Address"]}, None

            app.evaluate = read
            headers["X-Guixu-Consent"] = "rpc"
            mixed = {**headers, "X-Guixu-Sample": "erc721"}
            for route in ("/api/sample", "/api/sandbox"):
                assert request(app, owner, route, "POST", **mixed)[0] == 400
            assert request(app, owner, "/api/sandbox", "POST", **headers)[0] == 202
            headers = {"X-Guixu-Check": headers["X-Guixu-Check"]}
            for _ in range(50):
                status, raw = request(app, owner, "/api/outcome", **headers)
                if status != 202:
                    break
                time.sleep(0.02)
            assert status == 200 and json.loads(raw)["executionHost"] == "LOCAL_PREVIEW"
            assert json.loads(raw)["address"] == address
            assert request(app, secrets.token_hex(32), "/api/outcome", **headers)[0] == 404
        finally:
            app.shutdown()
            thread.join()


def test_no_session_or_foreign_origin_and_no_file_access(server):
    owner = secrets.token_hex(32)
    assert request(server, "", method="POST")[0] == 403
    assert request(server, owner, method="POST", Origin="https://example.com")[0] == 403
    assert request(server, owner, method="POST", Host="example.com")[0] == 403
    assert request(server, owner, "/../.guixu/eels/.git/config")[0] == 404
    assert request(server, owner, "/api/health")[0] == 200
    assert request(server, owner, "/")[0] == 200


def test_timeout_does_not_expose_worker_errors_and_expired_runs_disappear(server, monkeypatch):
    owner = secrets.token_hex(32)

    def interrupted(out, *, progress, **kwargs):
        progress("delegate", "0x" + "ab" * 20)
        raise subprocess.TimeoutExpired("private details", 1)

    monkeypatch.setattr(migration, "run", interrupted)
    server.ttl = 0.5
    path = "/api/jobs/" + json.loads(request(server, owner, method="POST")[1])["id"]
    last = poll(server, owner, path)[-1]
    assert last["state"] == "failed" and last["step"] == "delegate"
    assert "超时" in last["error"] and "private details" not in str(last)
    assert request(server, owner, path + "/report.html")[0] == 409
    assert request(server, owner, method="POST")[0] == 202
    time.sleep(0.6)
    assert request(server, owner, path)[0] == 404


def test_capacity_and_same_session_double_submit(server, monkeypatch):
    release = threading.Event()

    def waiting(out, **kwargs):
        release.wait(timeout=5)
        raise ValueError("not a complete run")

    monkeypatch.setattr(migration, "run", waiting)
    a, b, c = (secrets.token_hex(32) for _ in range(3))
    try:
        assert request(server, a, method="POST")[0] == 202
        assert request(server, a, method="POST")[0] == 429
        assert request(server, b, method="POST")[0] == 202
        assert request(server, c, method="POST")[0] == 429
    finally:
        release.set()


@requires_engine
def test_worker_deadline_is_enforced():
    with pytest.raises(subprocess.TimeoutExpired):
        migration.run(None, progress=lambda *_: None, timeout=0.01)


def test_idle_shutdown_waits_until_reports_expire(server):
    # Starting the Finder helper must not shorten a report's remaining lifetime.
    server.idle_seconds = 1
    server.last_access = time.monotonic() - 10
    with server.lock:
        server.jobs["retained"] = ("owner", {"state": "passed", "expires": time.time() + 60})
    assert not server.idle()
    with server.lock:
        server.jobs.clear()
    assert server.idle()


def test_conditional_snapshot_binding(server):
    owner = secrets.token_hex(32)
    addr = "0x" + "ab" * 20
    block = "0x" + "01" * 32
    key = server.store_snapshot(owner, {"address": addr, "header": {"hash": block}})
    h = {"X-Snapshot": key, "X-Public-Address": addr, "X-Block-Hash": block}

    def post(user):
        return request(server, user, "/api/conditional", "POST", **h)[0]

    assert post(owner) == 400
    h["X-Assume-Authorization"] = "yes"
    assert post(secrets.token_hex(32)) == 404
    h["X-Block-Hash"] = "wrong"
    assert post(owner) == 409
    h["X-Block-Hash"] = block
    h["X-Public-Address"] = "wrong"
    assert post(owner) == 409
    h["X-Public-Address"] = addr
    with server.lock:
        server.snapshots[key] = (owner, 0, {})
    assert post(owner) == 404


def test_expire_during_run(server, monkeypatch):
    from guixu import web

    state = {"address": "a", "header": {"hash": "h"}}
    key = server.store_snapshot("owner", state)
    state["address"] = "modified"

    def delayed(frozen):
        assert frozen["address"] == "a"
        server.snapshots[key] = ("owner", 0, None)
        return {}

    monkeypatch.setattr(web.conditional, "run", delayed)
    headers = {
        "X-Assume-Authorization": "yes",
        "X-Public-Address": "a",
        "X-Block-Hash": "h",
        "X-Snapshot": key,
    }
    assert server.rehearse("owner", headers)[0] == 404


def test_status_scoped_to_the_active_read(server, monkeypatch):
    from guixu import web

    owner, other = secrets.token_hex(32), secrets.token_hex(32)
    key = secrets.token_hex(16)
    extra = {"X-Guixu-Check": key, "X-Public-Address": "0x" + "23" * 20}
    entered, release = threading.Event(), threading.Event()

    def read(address, *, progress=None, **_):
        if progress:
            progress("核验合约证明 · 2/3")
        entered.set()
        release.wait(4)
        return 502, {"error": "模拟取证失败"}

    monkeypatch.setattr(web, "read_account", read)
    replies = []
    run = threading.Thread(
        target=lambda: replies.append(request(server, owner, "/api/sandbox", "POST", **extra))
    )
    run.start()
    try:
        assert entered.wait(2)
        code, data = request(server, owner, "/api/progress", **extra)
        assert code == 200 and json.loads(data)["stage"] == "核验合约证明 · 2/3"
        assert request(server, other, "/api/progress", **extra)[0] == 404
        assert request(server, owner, "/api/progress", **{"X-Guixu-Check": "0" * 32})[0] == 404
        assert request(server, owner, "/api/sandbox", "POST", **extra)[0] == 409
    finally:
        release.set()
        run.join()
    assert replies[0][0] == 502
    assert request(server, owner, "/api/progress", **extra)[0] == 404


def test_malformed_progress_identifier_never_starts_read(server, monkeypatch):
    from guixu import web

    monkeypatch.setattr(web, "read_account", lambda *a, **kw: (200, {"started": True}))
    r = request(
        server, secrets.token_hex(32), "/api/sandbox", "POST", **{"X-Guixu-Check": "hello"}
    )
    assert r[0] == 400


def test_only_named_data_sources_and_no_silent_failover(server, monkeypatch):
    from guixu import web

    monkeypatch.setattr(web, "local_executor", lambda: True)
    visited = []

    def unavailable(url, method, *params):
        visited.append((url, method))
        raise web.mainnet.RPCFailure("eth_chainId 网络连接失败或超时")

    monkeypatch.setattr(web.mainnet, "rpc", unavailable)
    owner = secrets.token_hex(32)
    headers = {"X-Public-Address": "0x" + "ab" * 20}
    for source in ("https://example.invalid", "another"):
        headers["X-Guixu-Provider"] = source
        assert request(server, owner, "/api/sandbox", "POST", **headers)[0] == 400
        assert not visited
    for source in ("drpc", "publicnode"):
        headers["X-Guixu-Provider"] = source
        assert request(server, owner, "/api/sandbox", "POST", **headers)[0] == 502
    assert visited == [
        ("https://eth.drpc.org", "eth_chainId"),
        ("https://ethereum-rpc.publicnode.com", "eth_chainId"),
    ]


def test_missing_web_executor_fails_before_disclosing_public_address(server, monkeypatch):
    from guixu import web

    monkeypatch.setattr(web, "local_executor", lambda: False)
    monkeypatch.setattr(web.mainnet, "rpc", lambda *_: pytest.fail("no network"))
    owner = secrets.token_hex(32)
    code, data = request(server, owner, "/api/health")
    assert code == 200 and json.loads(data)["engineReady"] is False
    code, data = request(
        server, owner, "/api/sandbox", "POST", **{"X-Public-Address": "0x" + "56" * 20}
    )
    assert code == 503 and "setup_eels.sh" in json.loads(data)["error"]
    code, data = request(server, owner, "/api/sample", "POST", **{"X-Guixu-Sample": "core"})
    assert code == 503 and "setup_eels.sh" in json.loads(data)["error"]
