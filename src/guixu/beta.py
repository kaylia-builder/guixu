"""Invited beta origin. Run behind a same-host Cloudflare Tunnel and Access application."""

import argparse
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path

import jwt
import waitress

from . import migration, samples, web, web_worker

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"(?:{_LABEL}\.)+[a-z]{{2,63}}")
_AUD = re.compile(r"[a-f0-9]{64}")
_HEADERS = (
    "X-Guixu-Check",
    "X-Guixu-Consent",
    "X-Guixu-Sample",
    "X-Guixu-Provider",
    "X-Guixu-Assets",
    "X-Snapshot",
    "X-Block-Hash",
    "X-Public-Address",
    "X-Assume-Authorization",
)


@dataclass(frozen=True)
class Settings:
    host: str
    issuer: str
    audience: str
    live: bool

    @classmethod
    def from_env(cls, env):
        host = env.get("GUIXU_BETA_HOST", "")
        team = env.get("GUIXU_ACCESS_TEAM", "")
        audience = env.get("GUIXU_ACCESS_AUD", "")
        live = env.get("GUIXU_BETA_LIVE", "0")
        if (
            not _HOST.fullmatch(host)
            or len(host) > 253
            or not re.fullmatch(_LABEL, team)
            or not _AUD.fullmatch(audience)
            or live not in ("0", "1")
        ):
            raise ValueError(
                "请核对 GUIXU_BETA_HOST、GUIXU_ACCESS_TEAM、GUIXU_ACCESS_AUD 和 GUIXU_BETA_LIVE。"
            )
        return cls(host, f"https://{team}.cloudflareaccess.com", audience, live == "1")


def verify_installation():
    root = Path(".guixu/eels")
    if not web.local_executor() or os.getenv("GUIXU_EVM"):
        raise RuntimeError("需安装项目固定版本 EELS，邀请测试不接受外部执行器路径。")
    try:
        git = ["git", "-C", root]
        revision = subprocess.check_output(
            [*git, "rev-parse", "HEAD"], text=True, timeout=10, stderr=subprocess.DEVNULL
        )
        if revision.strip() != migration.REVISION:
            raise RuntimeError("EELS 版本与项目指定版本不同。")
        subprocess.run(
            [*git, "diff", "--quiet", "HEAD", "--"],
            check=True,
            timeout=10,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("无法确认 EELS 安装及版本。") from exc
    for height, name, _ in samples.SAMPLES.values():
        if not (samples.ROOT / str(height) / (name + ".json")).is_file():
            raise RuntimeError("缺少内置公开证明，请从项目根目录运行。")


class Application:
    """One stateful origin. Only Access-signed application identities may use any route."""

    def __init__(self, settings):
        self.settings = settings
        self.keys = jwt.PyJWKClient(settings.issuer + "/cdn-cgi/access/certs", timeout=5)
        self.salt = secrets.token_bytes(32)
        self.service = web.Service(
            scope="invited", evaluator=web_worker.run, live=settings.live
        )

    def member(self, assertion):
        if not assertion:
            return None
        key = self.keys.get_signing_key_from_jwt(assertion)
        claims = jwt.decode(
            assertion,
            key.key,
            algorithms=["RS256"],
            audience=self.settings.audience,
            issuer=self.settings.issuer,
            options={"require": ["sub", "iat", "exp", "iss", "aud"]},
        )
        sub = claims["sub"]
        if not isinstance(sub, str) or not sub.strip() or claims.get("type") != "app":
            return None
        # No email, token or original subject is kept in job data or metrics.
        return hmac.digest(self.salt, sub.encode(), "sha256")

    def route(self, env):
        method = env["REQUEST_METHOD"]
        path = env["PATH_INFO"]
        if env.get("HTTP_HOST") != self.settings.host:
            return 403, {}
        if method not in ("GET", "POST") or env.get("QUERY_STRING"):
            return 400, {}
        if method == "POST" and env.get("HTTP_ORIGIN") != "https://" + self.settings.host:
            return 403, {}
        if env.get("CONTENT_LENGTH") not in ("", None, "0") or env.get(
            "HTTP_TRANSFER_ENCODING"
        ):
            return 400, {}
        try:
            member = self.member(env.get("HTTP_CF_ACCESS_JWT_ASSERTION"))
        except jwt.PyJWKClientConnectionError:
            return 503, {"error": "暂时无法核验邀请，请稍后再试。"}
        except (jwt.PyJWTError, ValueError, TypeError):
            member = None
        if member is None:
            return 403, {"error": "需要有效的测试邀请，请重新登录。"}
        app = self.service
        if method == "GET":
            if path in web.ASSETS:
                return 200, app.asset(path)
            if path == "/api/health":
                return 200, app.health()
        session = env.get("HTTP_X_GUIXU_SESSION", "")
        if not re.fullmatch(r"[a-f0-9]{64}", session):
            return 403, {}
        owner = member, session
        check = env.get("HTTP_X_GUIXU_CHECK")
        if method == "GET":
            if path in ("/api/outcome", "/api/evidence"):
                return app.outcome(owner, check, evidence=path == "/api/evidence")
            if path == "/api/progress":
                with app.lock:
                    stage = app.checks.get((owner, check))
                return (200, {"stage": stage}) if stage else (404, {})
            return app.lookup(owner, path)
        if path == "/api/clear":
            return app.clear(owner)
        if path == "/api/jobs":
            return app.submit(owner)
        if path not in web.CHECK_PATHS:
            return 404, {}
        if path in web.LIVE_PATHS:
            if not self.settings.live:
                return 403, {"error": "邀请测试只开放内置样本和测试账户。"}
            if env.get("HTTP_X_GUIXU_CONSENT") != "rpc":
                return 400, {"error": "请先确认公开地址的数据去向。"}
        headers = {
            name: env["HTTP_" + name.upper().replace("-", "_")]
            for name in _HEADERS
            if "HTTP_" + name.upper().replace("-", "_") in env
        }
        if path == "/api/sample" and "X-Public-Address" in headers:
            return 400, {"error": "内置样本无需输入地址。"}
        return app.check(owner, path, headers, background=True)

    def __call__(self, env, start_response):
        try:
            code, data = self.route(env)
        except Exception:
            code, data = 500, {"error": "服务暂时不可用，请稍后重试。"}
        filename = None
        mime = "application/json"
        if isinstance(data, bytes):
            path = env["PATH_INFO"]
            if path in web.ASSETS:
                mime = web.ASSETS[path][1]
            else:
                filename = path.rsplit("/", 1)[1]
                mime = "text/html" if filename.endswith(".html") else "application/json"
        else:
            data = json.dumps(data, ensure_ascii=False).encode()
        headers = [
            ("Content-Type", mime + "; charset=utf-8"),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", web.CSP),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
            ("X-Robots-Tag", "noindex, nofollow"),
        ]
        if code == 429:
            headers.append(("Retry-After", "60"))
        if filename:
            headers.append(("Content-Disposition", 'attachment; filename="' + filename + '"'))
        start_response(f"{code} {HTTPStatus(code).phrase}", headers)
        return [data]


def maintain(service, stop):
    """Purge on idle too. Emit aggregates only, never individual requests."""
    tick = 0
    while not stop.wait(1):
        service.service_actions()
        tick += 1
        if tick % 60 == 0:
            print(
                json.dumps(
                    {"guixu": service.stats.snapshot(), "active": service.health()["active"]}
                ),
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--check", action="store_true", help="check configuration without starting a service"
    )
    args = parser.parse_args()
    try:
        settings = Settings.from_env(os.environ)
        verify_installation()
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    if args.check:
        print("本机配置和执行器已检查，尚未核验公网路由、登录和真机。")
        return
    app = Application(settings)
    stop = threading.Event()
    cleaner = threading.Thread(target=maintain, args=(app.service, stop), daemon=True)
    cleaner.start()
    try:
        waitress.serve(
            app,
            host="127.0.0.1",
            port=args.port,
            threads=6,
            connection_limit=48,
            channel_timeout=20,
            max_request_header_size=32768,
            max_request_body_size=1024,
            outbuf_overflow=web.MAX_RESULT_BYTES * 2,
            expose_tracebacks=False,
            log_socket_errors=False,
            ident="GUIXU",
        )
    finally:
        stop.set()
        cleaner.join()


if __name__ == "__main__":
    main()
