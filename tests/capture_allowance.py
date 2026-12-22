"""Read-only archive for a finalized block with a nonzero WETH approval."""

import json
from pathlib import Path

from guixu import assets
from guixu import mainnet as m
from guixu.web import PUBLIC_RPC

OWNER = "0xc0ffee900e5bb96783e4e71bb5b9dea46b9e11ee"
BLOCK_HASH = "0xd1affe04044a2898a46760b72f3eaba35734467131aec4cba1a7f0836518d74d"
FILE = Path("fixtures/mainnet/26678937/allowance.json")
if __name__ == "__main__":
    slots = assets.slots(assets.WETH, OWNER, "0x0000000000000068f116a894984e2db1123eb395")
    wallet = m.capture(PUBLIC_RPC, OWNER, "26678937", [], BLOCK_HASH)
    m.verified_alloc(wallet, BLOCK_HASH)
    print("gas balance", int(wallet["balance"], 16))
    token = m.capture(PUBLIC_RPC, assets.WETH, "26678937", slots, BLOCK_HASH)
    m.verified_alloc(token, BLOCK_HASH)
    print([int(token["storage"][k], 16) for k in slots])
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps([wallet, token]))
