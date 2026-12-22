"""Offline three-way control. Output contains no signed payloads."""

import json
from pathlib import Path

from guixu import mainnet
from guixu import rehearsal as engine


def controls():
    s = json.loads(Path("fixtures/mainnet/26667143/wallet.json").read_text())
    a = s["address"].lower()
    h = s["header"]
    alloc = mainnet.verified_alloc(s)
    args = a, int(alloc[a]["nonce"], 16), int(h["baseFeePerGas"], 16)
    good = engine.prepare(*args)
    early = engine.prepare(*args, migration_gas_limit=1)
    for name, plan, expected in [
        ("early", early, [1, 1, 1, 0, 2]),
        ("success", good, [1] * 5),
        ("late", dict(good, migration=good["rollback"]), [1, 1, 1, 1, 0]),
    ]:
        _, step = engine.execute_step(
            h, engine.authorized_copy(alloc, a, plan), plan, a, "migration"
        )
        assert step["frames"] == list(map(hex, expected))
        yield name, step


if __name__ == "__main__":
    print(json.dumps(dict(controls()), indent=2))
