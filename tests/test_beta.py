"""Invited test deployment contract. Test identity data never leaves the process."""

import json
import time

import pytest

from guixu import web

jwt = pytest.importorskip("jwt", reason="run uv sync --locked --extra beta")
pytest.importorskip("waitress", reason="run uv sync --locked --extra beta")
pytest.importorskip("cryptography", reason="run uv sync --locked --extra beta")
from guixu import beta  # noqa: E402

HOST = "preview.example.org"
SITE = "https://" + HOST
ISSUER = "https://test-team.cloudflareaccess.com"
AUD = "a" * 64
ENV = {"GUIXU_BETA_HOST": HOST, "GUIXU_ACCESS_TEAM": "test-team", "GUIXU_ACCESS_AUD": AUD}


@pytest.fixture(scope="module")
def key():
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def issue(key, **changes):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": [AUD],
        "sub": "pilot-user",
        "type": "app",
        "iat": now,
        "exp": now + 120,
    }
    return jwt.encode(claims | changes, key, algorithm="RS256", headers={"kid": "test"})


@pytest.fixture
def pilot(monkeypatch, key):
    public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    public.update(kid="test", use="sig", alg="RS256")
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [public]})
    return beta.Application(beta.Settings.from_env(ENV))


def request(app, path, *, token="", method="GET", **extra):
    result = {}

    def start(status, headers):
        result.update(code=int(status.split()[0]), headers=dict(headers))

    env = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "HTTP_HOST": HOST,
        "HTTP_CF_ACCESS_JWT_ASSERTION": token,
        "HTTP_X_GUIXU_SESSION": "1" * 64,
    }
    if method == "POST":
        env.update(HTTP_ORIGIN=SITE)
    body = b"".join(app(env | extra, start))
    assert result["headers"]["Cache-Control"] == "no-store"
    assert result["headers"]["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in result["headers"]["Content-Security-Policy"]
    return result["code"], body


def test_invited_config_requires_explicit_cloudflare_settings():
    for missing in ENV:
        with pytest.raises(ValueError):
            beta.Settings.from_env({k: v for k, v in ENV.items() if k != missing})
    for field, value in [
        ("GUIXU_BETA_HOST", "localhost"),
        ("GUIXU_BETA_HOST", "http://domain.example.org"),
        ("GUIXU_ACCESS_TEAM", "team.example.org"),
        ("GUIXU_ACCESS_AUD", ""),
        ("GUIXU_BETA_LIVE", "true"),
    ]:
        with pytest.raises(ValueError):
            beta.Settings.from_env(ENV | {field: value})
    assert not beta.Settings.from_env(ENV).live


def test_invitation_and_verified_application_identity(pilot, key):
    for url in ["/", "/app.js", "/api/health", "/api/jobs"]:
        assert request(pilot, url)[0] == 403
    for difference in [
        {"sub": ""},
        {"aud": ["b" * 64]},
        {"iss": "https://other.example.org"},
        {"exp": int(time.time()) - 1},
        {"nbf": int(time.time()) + 60},
        {"type": "org"},
    ]:
        assert request(pilot, "/api/health", token=issue(key, **difference))[0] == 403
    token = issue(key)
    assert request(pilot, "/api/health", token=token, HTTP_HOST="local.example.org")[0] == 403
    assert request(pilot, "/api/clear", token=token, method="POST", HTTP_ORIGIN="")[0] == 403
    assert (
        request(
            pilot,
            "/api/clear",
            token=token,
            method="POST",
            HTTP_ORIGIN="https://other.example.org",
        )[0]
        == 403
    )
    assert request(pilot, "/api/metrics", token=token)[0] == 404
    status, body = request(pilot, "/", token=token)
    assert status == 200 and b'data-host="invited"' in body and b'data-live="no"' in body
    status, body = request(pilot, "/api/health", token=token)
    assert (
        status == 200
        and json.loads(body)["scope"] == "invited"
        and not json.loads(body)["live"]
    )
    assert token.encode() not in body and b"pilot-user" not in body


def test_invited_samples_only_mode_never_submits_an_address(pilot, key):
    for path in ["/api/account", "/api/sandbox", "/api/rehearsal"]:
        status, _ = request(
            pilot,
            path,
            method="POST",
            token=issue(key),
            HTTP_X_PUBLIC_ADDRESS="0x" + "11" * 20,
            HTTP_X_GUIXU_CONSENT="rpc",
            HTTP_X_GUIXU_CHECK="1" * 32,
        )
        assert status == 403
    assert not pilot.service.checks


def test_invited_migration_evidence_is_separate_and_scoped(pilot, key):
    ticket = "f" * 32
    token = issue(key)
    request_id = {"token": token, "HTTP_X_GUIXU_CHECK": ticket}
    owner = (pilot.member(token), "1" * 64)
    payload = {"report": {"status": "SUCCESS"}, "raw": {"snapshot": "private proof"}}
    pilot.service.outcomes[(owner, ticket)] = (time.monotonic() + 30, (200, payload))
    code, body = request(pilot, "/api/outcome", **request_id)
    assert code == 200 and json.loads(body)["hasEvidence"] and b"private proof" not in body
    code, body = request(pilot, "/api/evidence", **request_id)
    assert code == 200 and json.loads(body)["snapshot"] == "private proof"
    assert (
        request(pilot, "/api/evidence", **request_id, HTTP_X_GUIXU_SESSION="2" * 64)[0] == 404
    )
    other = dict(request_id, token=issue(key, sub="second-user"))
    assert request(pilot, "/api/evidence", **other)[0] == 404
    assert request(pilot, "/api/clear", token=token, method="POST")[0] == 200
    assert request(pilot, "/api/evidence", **request_id)[0] == 404


def test_no_bodies_or_query_parameters_in_pilot(pilot, key):
    for request_data in [
        {"CONTENT_LENGTH": "1"},
        {"QUERY_STRING": "sample=core"},
        {"HTTP_TRANSFER_ENCODING": "chunked"},
    ]:
        status, _ = request(
            pilot,
            "/api/sample",
            token=issue(key),
            method="POST",
            HTTP_X_GUIXU_SAMPLE="core",
            HTTP_X_GUIXU_CHECK="2" * 32,
            **request_data,
        )
        assert status == 400
    assert not pilot.service.checks


def test_maintenance_purges_while_idle_and_logs_only_totals(pilot, capsys):
    app = pilot.service
    private = "member-for-test"
    app.jobs["test-id"] = (private, {"state": "failed", "expires": 0})
    app.files["test-id"] = {"report.html": b"account history"}
    app.snapshots["handle"] = (private, 0, "wallet")
    app.outcomes[(private, "read")] = (0, (200, {"address": "0xexample"}))
    app.stats.finish("jobs", 504)

    class Stop:
        ticks = 0

        def wait(self, seconds):
            assert seconds == 1
            self.ticks += 1
            return self.ticks > 60

    beta.maintain(app, Stop())
    assert not (app.jobs or app.files or app.snapshots or app.outcomes)
    data = capsys.readouterr().out
    assert json.loads(data) == {"guixu": app.stats.snapshot(), "active": 0}
    assert not any(word in data for word in (private, "wallet", "address", "test-id", "handle"))


def test_test_account_downloads_are_bound_to_both_identity_and_tab(pilot, key):
    session = "1" * 64
    token = issue(key)
    owner = (pilot.member(token), session)
    job_id = "c" * 32
    app = pilot.service
    app.jobs[job_id] = (owner, {"state": "passed", "expires": time.time() + 10})
    app.files[job_id] = {"report.html": b"example report", "migration.json": b"{}"}
    for suffix in ("", "/report.html", "/migration.json"):
        path = f"/api/jobs/{job_id}{suffix}"
        assert request(pilot, path, token=token)[0] == 200
        assert request(pilot, path, token=token, HTTP_X_GUIXU_SESSION="2" * 64)[0] == 404
        assert request(pilot, path, token=issue(key, sub="second-user"))[0] == 404
    assert request(pilot, "/api/clear", token=token, method="POST")[0] == 200
    assert not app.jobs and not app.files


def test_invitations_bind_results_and_clear_to_user_and_browser(pilot, key):
    token = issue(key)
    other = issue(key, sub="different-member")
    check = "2" * 32
    ident = {"token": token, "HTTP_X_GUIXU_CHECK": check}
    pilot.service.evaluate = lambda *args: (200, {"value": "isolated"}, {"header": {}})
    code, body = request(
        pilot, "/api/sample", method="POST", **ident, HTTP_X_GUIXU_SAMPLE="core"
    )
    assert code == 202 and b"isolated" not in body
    for _ in range(100):
        code, body = request(pilot, "/api/outcome", **ident)
        if code != 202:
            break
        time.sleep(0.01)
    assert code == 200 and json.loads(body)["value"] == "isolated"
    assert request(pilot, "/api/outcome", **(ident | {"token": other}))[0] == 404
    assert (
        request(pilot, "/api/outcome", **(ident | {"HTTP_X_GUIXU_SESSION": "2" * 64}))[0] == 404
    )
    assert request(pilot, "/api/clear", method="POST", token=other)[0] == 200
    assert request(pilot, "/api/outcome", **ident)[0] == 200
    assert request(pilot, "/api/clear", method="POST", token=token)[0] == 200
    assert request(pilot, "/api/outcome", **ident)[0] == 404
    assert not pilot.service.snapshots


def test_pilot_live_requires_separate_rpc_consent(pilot, key):
    app = beta.Application(beta.Settings.from_env(ENV | {"GUIXU_BETA_LIVE": "1"}))
    app.service.evaluate = lambda *args: (200, {}, None)
    headers = {
        "token": issue(key),
        "HTTP_X_PUBLIC_ADDRESS": "0x" + "11" * 20,
        "HTTP_X_GUIXU_CHECK": "0" * 32,
    }
    assert request(app, "/api/sandbox", method="POST", **headers)[0] == 400
    assert (
        request(app, "/api/sandbox", method="POST", **headers, HTTP_X_GUIXU_CONSENT="rpc")[0]
        == 202
    )


def test_unavailable_identity_provider_is_reported_without_details(pilot, key, monkeypatch):
    def unavailable(*a):
        raise jwt.PyJWKClientConnectionError("provider diagnostic")

    monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt", unavailable)
    code, body = request(pilot, "/", token=issue(key))
    assert code == 503 and b"diagnostic" not in body
    assert not pilot.service.checks


def test_old_service_without_pinned_runtime_is_not_ready(monkeypatch):
    monkeypatch.setattr(web, "local_executor", lambda: False)
    with pytest.raises(RuntimeError, match="EELS"):
        beta.verify_installation()


def test_deployment_template_serves_wallet_form_and_requires_consent(pilot, key):
    from pathlib import Path

    env = dict(
        line.split("=", 1)
        for line in Path("deploy/pilot.env.example").read_text().splitlines()
        if line and not line.startswith("#")
    )
    app = beta.Application(
        beta.Settings.from_env(ENV | {"GUIXU_BETA_LIVE": env["GUIXU_BETA_LIVE"]})
    )
    token = issue(key)
    status, body = request(app, "/", token=token)
    assert status == 200 and b'data-live="yes"' in body
    app.service.evaluate = lambda *a: pytest.fail("no unconsented requests")
    status, _ = request(
        app,
        "/api/sandbox",
        method="POST",
        token=token,
        HTTP_X_PUBLIC_ADDRESS="0x" + "11" * 20,
        HTTP_X_GUIXU_CHECK="1" * 32,
    )
    assert status == 400 and not app.service.checks
