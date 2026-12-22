"""Read-only fixture collection. Provisional slot discovery is never acceptance."""

import json
from pathlib import Path

from guixu import fork
from guixu import mainnet as m
from guixu import public_nft as nft
from guixu.web import PUBLIC_RPC as url


def capture():
    cache = Path(".guixu/acceptance/nft-discovery.json")
    data = json.loads(cache.read_text()) if cache.exists() else {}

    def persist():
        cache.write_text(json.dumps(data))

    if "wallet" not in data:
        data["wallet"] = m.capture(url, nft.OWNER, "26678905", [], nft.BLOCK_HASH)
        persist()
    wallet = data["wallet"]
    alloc = m.verified_alloc(wallet, nft.BLOCK_HASH)
    h = wallet["header"]
    tag = {"blockHash": nft.BLOCK_HASH, "requireCanonical": True}
    if "token" not in data:
        data["token"] = fork.account(url, nft.TOKEN, tag)
        persist()
    alloc[nft.TOKEN] = data["token"]
    if "id" not in data:
        data["id"] = int(fork.call(url, nft.OWNER, nft.INDEX, tag)["value"], 16)
        persist()
    n = data["id"]
    print("id", n, flush=True)
    for i in range(40):
        results = (
            nft.execute(h, alloc, [nft.INDEX, *nft.views(n)])
            + nft.execute(h, alloc, [nft.transfer(n), nft.REVOKE], probe=True)
            + nft.execute(h, alloc, [nft.transfer(n)], nft.OPERATOR, True)
        )
        missing = set()
        for r in results:
            if "missing" in r:
                assert r["missing"]["address"] == nft.TOKEN, r
                missing.add(r["missing"]["slot"])
            elif r["error"]:
                raise ValueError(r)
        if not missing:
            break
        print("missing", len(missing), flush=True)
        for k in sorted(missing):
            data["token"]["storage"][k] = m.rpc(
                url, "eth_getStorageAt", nft.TOKEN, hex(int(k, 16)), tag
            )
            persist()
    else:
        raise ValueError("incomplete")
    token = fork.prove(url, h, nft.TOKEN, alloc[nft.TOKEN])
    nft.FILE.parent.mkdir(parents=True, exist_ok=True)
    nft.FILE.write_text(json.dumps([wallet, token]))
    print("verified", len(token["storage"]))


if __name__ == "__main__":
    capture()
