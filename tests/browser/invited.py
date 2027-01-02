"""End-to-end pilot UI on loopback. The local fixture supplies a synthetic Access identity."""

import argparse
import json
import os
import subprocess
import threading
import time
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from waitress import create_server

from guixu import beta


def exercise(live, *, measure=False):
    settings = beta.Settings.from_env(
        {
            "GUIXU_BETA_HOST": "preview.example.org",
            "GUIXU_ACCESS_TEAM": "test-team",
            "GUIXU_ACCESS_AUD": "a" * 64,
            "GUIXU_BETA_LIVE": str(int(live)),
        }
    )
    app = beta.Application(settings)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    assertion = jwt.encode(
        {
            "sub": "browser-fixture",
            "type": "app",
            "iss": settings.issuer,
            "aud": [settings.audience],
            "iat": now,
            "exp": now + 900,
        },
        private,
        algorithm="RS256",
        headers={"kid": "fixture"},
    )

    def gateway(env, start):
        if env.get("HTTP_HOST") != address or env.get("HTTP_ORIGIN", origin) != origin:
            start("403 Forbidden", [])
            return [b""]
        if env.get("PATH_INFO") in ("/api/account", "/api/sandbox", "/api/rehearsal") and not (
            measure
            and env.get("HTTP_X_PUBLIC_ADDRESS") == "0x95222290dd7278aa3ddd389cc1e1d165cc4bafe5"
            and env.get("HTTP_X_GUIXU_PROVIDER") == "drpc"
        ):
            start("403 Forbidden", [])
            return [b""]
        env["HTTP_HOST"] = settings.host
        if "HTTP_ORIGIN" in env:
            env["HTTP_ORIGIN"] = "https://" + settings.host
        env["HTTP_CF_ACCESS_JWT_ASSERTION"] = assertion
        return app(env, start)

    public = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    public.update(kid="fixture", use="sig", alg="RS256")
    with patch.object(app.keys, "fetch_data", return_value={"keys": [public]}):
        server = create_server(gateway, host="127.0.0.1", port=0, threads=4)
        address = f"127.0.0.1:{server.effective_port}"
        origin = f"http://{address}"
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        try:
            subprocess.run(
                ["node", "tests/browser/invited.cjs"],
                check=True,
                timeout=720 if measure else 360,
                env={
                    **os.environ,
                    "GUIXU_TEST_ORIGIN": origin,
                    "GUIXU_TEST_LIVE": str(int(live)),
                    "GUIXU_PREVIEW": "0",
                    "GUIXU_MEASURE_RPC": str(int(measure)),
                },
            )
            if not live or measure:
                assert not (
                    app.service.snapshots
                    or app.service.outcomes
                    or app.service.jobs
                    or app.service.files
                )
            usage = app.service.stats.snapshot()
            if measure:
                assert usage["sandbox"]["rpcCalls"] > 0
                assert usage["sandbox"]["ok"] == usage["conditional"]["ok"] == 1
                assert usage["conditional"]["rpcCalls"] == 0
                print(json.dumps(usage))
            else:
                assert sum(x["rpcCalls"] for x in usage.values()) == 0
        finally:
            server.task_dispatcher.shutdown()
            server.trigger.pull_trigger(server.close)
            worker.join(5)
            assert not worker.is_alive()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--measure-rpc",
        action="store_true",
        help="read only the non-archived public address 0x9522…afe5 from dRPC",
    )
    args = parser.parse_args()
    beta.verify_installation()
    if not args.measure_rpc:
        exercise(False)
    exercise(True, measure=args.measure_rpc)
