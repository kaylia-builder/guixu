"""Replay only three public WETH proof slots, never query RPC. Temporary test server."""

import json
import os
import subprocess
from pathlib import Path
from threading import Thread

from guixu import assets, fork, mainnet, web

report_test = os.environ.get("GUIXU_REPORT_TEST") == "1"
fixture = "weth.json" if report_test else "dead-weth.json"
wallet, token = json.loads(Path("fixtures/mainnet/26678841", fixture).read_text())
a = wallet["address"]
head = wallet["header"]
rows = {a: wallet, assets.WETH: token}
keys = assets.slots(assets.WETH, a, assets.PERMIT2)
queries = ["0x70a08231" + mainnet.word(owner)[2:] for owner in (a, assets.RECEIVER)]
queries.append("0xdd62ed3e" + mainnet.word(a)[2:] + mainnet.word(assets.PERMIT2)[2:])
refs = dict(zip(queries, [token["storage"][k] for k in keys], strict=True))


def rpc(url, method, *args):
    if method == "eth_chainId":
        return "0x1"
    if method == "eth_getBlockByNumber":
        return head
    assert args[-1] == {"blockHash": head["hash"], "requireCanonical": True}
    if method == "eth_call":
        assert args[0]["to"] == assets.WETH
        return refs[args[0]["data"]]
    row = rows[args[0]]
    if method == "eth_getStorageAt":
        return row["storage"][mainnet.word(args[1])]
    if method == "eth_getProof":
        assert sorted(row["storage"]) == args[1]
        return row["proof"]
    return row[
        {
            "eth_getCode": "code",
            "eth_getBalance": "balance",
            "eth_getTransactionCount": "nonce",
        }[method]
    ]


def plan(chain, addr):
    assert chain == 1 and addr == a
    return [
        {
            "label": ["离线 WETH 持有人余额", "离线 WETH 接收方余额", "离线 WETH Permit2 额度"][
                i
            ],
            "to": assets.WETH,
            "data": q,
        }
        for i, q in enumerate(queries)
    ]


if __name__ == "__main__":
    mainnet.rpc = fork.rpc = rpc
    fork.default_plan = plan
    with web.Server(0) as app:
        Thread(target=app.serve_forever, daemon=True).start()
        try:
            subprocess.run(
                [
                    "node",
                    "tests/browser/statement.cjs"
                    if report_test
                    else "tests/browser/conditional.cjs",
                ],
                check=True,
                env={
                    **os.environ,
                    "OFFLINE_PORT": str(app.server_port),
                    "DEAD": "0" if report_test else "1",
                    "ADDRESS": a,
                },
            )
        finally:
            app.shutdown()
