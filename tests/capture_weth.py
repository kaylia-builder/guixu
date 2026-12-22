"""Optional public read-only evidence collection, never called by pytest."""

import json
from pathlib import Path

from guixu import mainnet as m
from guixu.fork_plan import PERMIT2, WETH
from guixu.web import PUBLIC_RPC

a = "0x000000000000000000000000000000000000dead"


def slot(a, n):
    return "0x" + m.digest(m.raw(m.word(a)) + m.raw(m.word(n))).hex()


if __name__ == "__main__":
    w = m.capture(PUBLIC_RPC, a, "finalized", [])
    m.verified_alloc(w)
    h = w["header"]
    slots = [slot(a, "3"), slot("0xbeefcafe", "3"), slot(PERMIT2, slot(a, "4"))]
    t = m.capture(PUBLIC_RPC, WETH[1], h["number"], slots, h["hash"])
    m.verified_alloc(t, h["hash"])
    print(int(h["number"], 16), [int(t["storage"][k], 16) for k in slots])
    Path(".guixu/acceptance/dead-weth.json").write_text(json.dumps([w, t]))
