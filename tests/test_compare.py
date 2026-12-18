import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from guixu.archive import load
from guixu.cli import main
from guixu.compare import compare, read_receipt
from guixu.protocol import logs_bloom, parse_logs, raw

ARCHIVE = Path(__file__).resolve().parents[1] / "fixtures" / "8510"


@pytest.fixture
def pair():
    data = load(ARCHIVE)
    return data["receipts"][33], data["receipt"]


def test_bloom_includes_address_and_topics_only(pair):
    block, _ = pair
    logs = parse_logs(block["logs"])
    expected = raw(block["logsBloom"], 256)
    assert logs_bloom(logs).to_bytes(256, "big") == expected
    logs[0][2] = b"changed data"
    assert logs_bloom(logs).to_bytes(256, "big") == expected
    logs[0][1].pop()
    assert logs_bloom(logs).to_bytes(256, "big") != expected
    assert logs_bloom([]) == 0


def test_archive_pair(pair):
    report = compare(*pair)
    assert report["receipt_bytes_equal"]
    assert report["receipt_differences"] == []
    assert report["rpc_differences"] == ["status", "logs", "logsBloom"]
    assert report["execution_keys_differ"]
    assert report["reference"]["top_bloom_matches_frames"]
    assert report["reference"]["top_logs_match_frames"]
    assert report["candidate"]["top_bloom_matches_frames"] is False
    assert report["candidate"]["top_logs_match_frames"] is False


def test_log_metadata_ignored_but_ordered_payload_matters(pair):
    reference, _ = pair
    other = deepcopy(reference)
    other["logs"][0].pop("blockHash")
    other["frameReceipts"][2]["logs"][0].pop("logIndex")
    assert compare(reference, other)["rpc_differences"] == []
    assert compare(reference, other)["receipt_bytes_equal"]
    other["frameReceipts"][2]["logs"][0]["topics"].reverse()
    report = compare(reference, other)
    assert report["receipt_differences"] == ["frameReceipts[2].logs"]
    assert not report["receipt_bytes_equal"]
    assert not report["candidate"]["top_logs_match_frames"]
    assert report["candidate"]["top_bloom_matches_frames"]


def test_missing_optional_fields_are_unknown(pair):
    block, candidate = pair
    for key in ("status", "gasUsed", "logs", "logsBloom"):
        candidate.pop(key)
    result = compare(block, candidate)
    assert result["receipt_bytes_equal"]
    assert result["rpc_differences"] == ["status", "gasUsed", "logs", "logsBloom"]
    for key in (
        "status",
        "gas_used",
        "top_log_count",
        "top_logs_match_frames",
        "top_bloom_matches_frames",
    ):
        assert result["candidate"][key] is None


@pytest.mark.parametrize(
    "field", ["transactionHash", "blockHash", "transactionIndex", "blockNumber", "type"]
)
def test_unrelated_receipt_refused(pair, field):
    left, right = pair
    right[field] = "0x" + "00" * 32 if field.endswith("Hash") else "0x0"
    with pytest.raises(ValueError, match=field):
        compare(left, right)


def test_conflicting_frame_gas_refused(pair):
    left, right = pair
    right["frameReceipts"][0]["executionGasUsed"] = "0x1"
    with pytest.raises(ValueError, match="conflicting"):
        compare(left, right)


@pytest.mark.parametrize(
    "response",
    [
        None,
        [],
        {"jsonrpc": "2.0", "result": None},
        {"jsonrpc": "2.0", "error": {"code": -32601}},
    ],
)
def test_missing_rpc_result(tmp_path, response):
    file = tmp_path / "candidate.json"
    file.write_text(json.dumps(response))
    with pytest.raises(ValueError):
        read_receipt(file)


def test_compare_cli_exit_and_fields(pair, tmp_path, monkeypatch, capsys):
    args = ["guixu", "compare", "--archive", str(ARCHIVE), "--json"]
    monkeypatch.setattr(sys, "argv", args)
    assert main() == 0
    assert json.loads(capsys.readouterr().out)["receipt_bytes_equal"]
    candidate = pair[1]
    candidate["frameReceipts"][0]["gasUsed"] = "0x1"
    candidate["payer"] = "0x" + "11" * 20
    candidate["cumulativeGasUsed"] = "0x1"
    file = tmp_path / "candidate.json"
    file.write_text(json.dumps(candidate))
    args.extend(["--against", str(file)])
    assert main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["receipt_differences"] == [
        "cumulativeGasUsed",
        "payer",
        "frameReceipts[0].execution",
    ]
    assert not result["receipt_bytes_equal"]


def test_other_index_with_envelope(tmp_path, monkeypatch, capsys):
    file = tmp_path / "other.json"
    file.write_text(
        json.dumps({"jsonrpc": "2.0", "id": 1, "result": load(ARCHIVE)["receipts"][5]})
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["guixu", "compare", "--index", "5", "--against", str(file), "--archive", str(ARCHIVE)],
    )
    assert main() == 0
    assert "Protocol receipt: MATCH" in capsys.readouterr().out
