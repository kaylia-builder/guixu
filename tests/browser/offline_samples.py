"""Exercise the browser with all network-facing RPC functions disabled."""

import os
import subprocess
from threading import Thread

from guixu import fork, mainnet, web

calls = []


def forbidden(*args, **kwargs):
    calls.append(args[1])
    raise AssertionError("Offline archive attempted network access")


if __name__ == "__main__":
    mainnet.rpc = fork.rpc = forbidden
    with web.Server(0) as app:
        Thread(target=app.serve_forever, daemon=True).start()
        try:
            subprocess.run(
                ["node", "tests/browser/samples.cjs"],
                check=True,
                env={**os.environ, "GUIXU_PORT": str(app.server_port)},
            )
        finally:
            app.shutdown()
    assert not calls
