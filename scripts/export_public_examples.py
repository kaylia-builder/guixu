"""Export static examples from the pinned local EELS and public archives only.

Run from the project root with .venv/bin/python scripts/export_public_examples.py DIR.
The directory is the only input. No RPC provider, address or session is accepted.
"""

import argparse
import json
import re
import socket
from pathlib import Path
from unittest.mock import patch

from guixu import account_rehearsal, mainnet, readiness, samples, web


def check(app, path, headers):
    code, data = app.check(("offline", "export"), path, headers)
    if code != 200:
        raise RuntimeError(f"Offline {path} failed ({code})")
    return data


def account():
    app = web.Service(scope="invited", live=False)
    report = check(app, "/api/demo", {"X-Assume-Authorization": "yes"})["report"]
    address = account_rehearsal.EXAMPLE_ADDRESS
    if not (
        report["source"] == "PUBLIC_ARCHIVE"
        and report["status"] == "SUCCESS"
        and report["address"] == address[:6] + "…" + address[-4:]
        and report["hash"] == samples.BLOCKS[samples.SAMPLES[account_rehearsal.EXAMPLE][0]]
        and report["original"]["rollback"]["restored"]
        and report["funded"]["native_probe"]["status"] == "SUCCESS"
    ):
        raise ValueError("Unverified public account report")
    if re.search(
        r'0x[\da-f]{40}(?![\da-f])|balance_?wei|accountProof|inventory|"raw"',
        json.dumps(report),
        re.I,
    ):
        raise ValueError("Unexpected private detail in account report")
    return report


def asset_example(key):
    app = web.Service(scope="invited", live=False)
    read = check(app, "/api/sample", {"X-Guixu-Sample": key})
    handle = read.pop("snapshot")
    result = check(
        app,
        "/api/conditional",
        {
            "X-Snapshot": handle,
            "X-Block-Hash": read["hash"],
            "X-Public-Address": read["address"],
            "X-Assume-Authorization": "yes",
        },
    )
    if read["source"] != "PUBLIC_ARCHIVE" or not readiness.evidence_ok(key, read, result):
        raise ValueError(f"Unverified public example: {key}")
    del read["executionHost"], result["executionHost"]
    if handle in json.dumps([read, result]):
        raise ValueError(f"Unexpected snapshot handle in {key}")
    return {"read": read, "result": result}


def export(directory):
    readiness.verify_installation()
    with (
        patch.object(socket.socket, "connect", side_effect=AssertionError) as connect,
        patch.object(mainnet, "urlopen", side_effect=AssertionError) as request,
    ):
        examples = {"account": account()}
        for key in samples.SAMPLES:
            examples[key] = asset_example(key)
            print(f"Verified {key}", flush=True)
        connect.assert_not_called()
        request.assert_not_called()

    files = {}
    for name, example in examples.items():
        text = json.dumps(example, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # The public WETH snapshot is a map of balances, not a session handle.
        if re.search(
            r'"snapshot":"|"(?:executionHost|authorization|cookie|session|privateKey|secret|jwt|'
            r'X-Guixu-[^"]*)":|https?://|/Users/|/home/',
            text,
            re.I,
        ):
            raise ValueError(f"Unexpected private field in {name}")
        files[directory / f"{name}.json"] = text + "\n"
    directory.mkdir(parents=True, exist_ok=True)
    for path, contents in files.items():
        path.write_text(contents, encoding="utf-8")
        if path.read_text(encoding="utf-8") != contents:
            raise OSError("Public export readback failed")
    print(f"Verified {len(files)} offline reports, no RPC")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    export(parser.parse_args().directory)
