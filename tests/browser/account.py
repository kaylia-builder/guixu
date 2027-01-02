"""Exercise the default account UI with actual EELS and a strictly offline RPC fixture."""

import json
import os
import subprocess
import threading
from collections import Counter

from guixu import fork, mainnet, samples, web

wallet = json.loads((samples.ROOT / "26679832/usdc.json").read_text())["snapshots"][0]
calls = Counter()


def rpc(url, method, *args):
    calls[method] += 1
    assert url == "https://eth.drpc.org"
    if method == "eth_chainId":
        return "0x1"
    if method == "eth_getBlockByNumber":
        assert args == ("finalized", False)
        return wallet["header"]
    assert args[0] == wallet["address"]
    assert args[-1] == {"blockHash": wallet["header"]["hash"], "requireCanonical": True}
    if method == "eth_getProof":
        assert args[1] == []
    return wallet[
        {
            "eth_getProof": "proof",
            "eth_getBalance": "balance",
            "eth_getTransactionCount": "nonce",
            "eth_getCode": "code",
        }[method]
    ]


if __name__ == "__main__":
    mainnet.rpc = fork.rpc = rpc
    with web.Server(0) as app:
        server = threading.Thread(target=app.serve_forever, daemon=True)
        server.start()
        try:
            subprocess.run(
                ["node", "tests/browser/account.cjs"],
                check=True,
                timeout=150,
                env={**os.environ, "GUIXU_TEST_ORIGIN": app.origin},
            )
            assert calls == dict.fromkeys(
                (
                    "eth_chainId",
                    "eth_getBlockByNumber",
                    "eth_getProof",
                    "eth_getBalance",
                    "eth_getTransactionCount",
                    "eth_getCode",
                ),
                1,
            ), calls
            assert not (app.snapshots or app.outcomes or app.checks)
        finally:
            app.shutdown()
            server.join()
