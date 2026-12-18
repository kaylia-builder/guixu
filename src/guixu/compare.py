"""Compare a receipt from another RPC route with a verified block receipt."""

import json
from pathlib import Path

from .protocol import FrameReceipt, encode_receipt, logs_bloom, parse_logs, qty, raw


def read_receipt(path: Path) -> dict:
    obj = json.loads(path.read_bytes())
    if not isinstance(obj, dict):
        raise ValueError("expected a single JSON receipt or JSON-RPC response")
    if "jsonrpc" in obj:
        if obj["jsonrpc"] != "2.0" or "error" in obj or not isinstance(obj.get("result"), dict):
            raise ValueError("expected a successful receipt response")
        obj = obj["result"]
    return obj


def _projection(obj, frames):
    logs = [log for frame in frames for log in frame.logs]
    flat = parse_logs(obj["logs"]) if obj.get("logs") is not None else None
    bloom = raw(obj["logsBloom"], 256) if obj.get("logsBloom") is not None else None
    return {
        "status": qty(obj["status"]) if obj.get("status") is not None else None,
        "gas_used": qty(obj["gasUsed"]) if obj.get("gasUsed") is not None else None,
        "frame_log_count": len(logs),
        "top_log_count": len(flat) if flat is not None else None,
        "top_logs_match_frames": flat == logs if flat is not None else None,
        "top_bloom_matches_frames": (
            bloom == logs_bloom(logs).to_bytes(256, "big") if bloom is not None else None
        ),
        "execution_keys": sorted(
            {
                key
                for frame in obj["frameReceipts"]
                for key in ("executionGasUsed", "gasUsed")
                if key in frame
            }
        ),
    }


def _changed_fields(left, right, left_frames, right_frames):
    fields = []
    if qty(left["cumulativeGasUsed"]) != qty(right["cumulativeGasUsed"]):
        fields.append("cumulativeGasUsed")
    if raw(left["payer"], 20) != raw(right["payer"], 20):
        fields.append("payer")
    if len(left_frames) != len(right_frames):
        fields.append("frameReceipts.length")
    for i, (a, b) in enumerate(zip(left_frames, right_frames)):
        for key in ("status", "execution", "state", "logs"):
            if getattr(a, key) != getattr(b, key):
                fields.append(f"frameReceipts[{i}].{key}")
    return fields


def compare(reference: dict, candidate: dict) -> dict:
    for key in ("blockHash", "transactionHash"):
        if raw(reference[key], 32) != raw(candidate[key], 32):
            raise ValueError(f"cannot compare different {key} values")
    for key in ("type", "blockNumber", "transactionIndex"):
        if qty(reference[key]) != qty(candidate[key]):
            raise ValueError(f"cannot compare different {key} values")
    if qty(reference["type"]) != 6:
        raise ValueError("expected frame receipts")
    left = [FrameReceipt.parse(f) for f in reference["frameReceipts"]]
    right = [FrameReceipt.parse(f) for f in candidate["frameReceipts"]]
    before, after = _projection(reference, left), _projection(candidate, right)
    changed = []
    for name, parse in (
        ("status", qty),
        ("gasUsed", qty),
        ("logs", parse_logs),
        ("logsBloom", raw),
    ):
        a, b = reference.get(name), candidate.get(name)
        if (a is None) != (b is None) or (a is not None and parse(a) != parse(b)):
            changed.append(name)
    return {
        "hash": reference["transactionHash"],
        "index": qty(reference["transactionIndex"]),
        "receipt_bytes_equal": encode_receipt(reference, left)
        == encode_receipt(candidate, right),
        "receipt_differences": _changed_fields(reference, candidate, left, right),
        "rpc_differences": changed,
        "execution_keys_differ": before["execution_keys"] != after["execution_keys"],
        "reference": before,
        "candidate": after,
    }


def render(report):
    print(f"#{report['index']}  {report['hash']}")
    print("Protocol receipt:", "MATCH" if report["receipt_bytes_equal"] else "DIFFERENT")
    if report["receipt_differences"]:
        print("Changed receipt fields:", ", ".join(report["receipt_differences"]))
    print("Changed RPC fields:", ", ".join(report["rpc_differences"]) or "none")
    print(f"{'RPC field':28} {'Block':>14} {'Candidate':>14}")
    for name in (
        "status",
        "gas_used",
        "frame_log_count",
        "top_log_count",
        "top_logs_match_frames",
        "top_bloom_matches_frames",
    ):
        a, b = (report[side][name] for side in ("reference", "candidate"))
        print(
            f"{name:28} {str(a) if a is not None else 'unknown':>14} {str(b) if b is not None else 'unknown':>14}"
        )
    if report["execution_keys_differ"]:
        print(
            "Execution fields:",
            ", ".join(report["reference"]["execution_keys"]),
            "vs",
            ", ".join(report["candidate"]["execution_keys"]),
        )
