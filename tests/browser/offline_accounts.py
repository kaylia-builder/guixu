"""Exercise both wallet entry points with public proofs and offline fault injection."""

import json
import os
import subprocess
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from guixu import fork, mainnet, web


def exercise():
    cases = {"absent": "0x" + "12" * 20, "node": "0x" + "34" * 20}
    snapshots = {}
    for name in ("account", "contract", "wallet"):
        snap = json.loads(Path("fixtures/mainnet/26667143", name + ".json").read_text())
        # Both entry points request an account proof without storage slots.
        snap["storage"] = {}
        snap["proof"]["storageProof"] = []
        if name == "wallet":
            del snap["proof"]["accountProof"]
        cases[name] = snap["address"]
        snapshots[snap["address"]] = snap

    def capture(url, address, *_):
        if address == cases["node"]:
            raise mainnet.RPCFailure("eth_getProof: HTTP 503")
        if address == cases["absent"]:
            raise ValueError("account absent at this block, nothing to restore")
        return snapshots[address]

    def missing_target(*_):
        # The identity is proven, but the delegate code cannot be imported.
        raise mainnet.RPCFailure("eth_getCode: HTTP 503")

    with (
        patch.object(mainnet, "capture", capture),
        patch.object(mainnet, "rpc", missing_target),
        patch.object(fork, "rpc", missing_target),
        web.Server(0, preview=True) as app,
    ):
        # Keep evaluation in process so the isolated worker cannot bypass the mocks.
        app.evaluate = web.evaluate
        thread = Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run(
                ["node", "tests/browser/offline_accounts.cjs"],
                check=True,
                timeout=90,
                env={
                    **os.environ,
                    "GUIXU_TEST_ORIGIN": app.origin,
                    "GUIXU_TEST_CASES": json.dumps(cases),
                },
            )
            assert not (app.snapshots or app.outcomes or app.checks)
        finally:
            app.shutdown()
            thread.join()


if __name__ == "__main__":
    exercise()
