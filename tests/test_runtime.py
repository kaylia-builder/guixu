"""Run budgets and process-local aggregate measurements for web jobs."""

import io
import json
import time
from decimal import Decimal

import pytest

from guixu import fork, mainnet, runtime


def test_parallel_reads_share_one_request_budget_and_report_bytes(monkeypatch):
    body = b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'
    calls = []

    def read(request, timeout):
        calls.append(request.full_url)
        return io.BytesIO(body)

    monkeypatch.setattr(mainnet, "urlopen", read)
    meter = runtime.Meter(max_calls=3)
    with meter:
        assert (
            fork.parallel(lambda _: fork.rpc("https://node.invalid", "eth_chainId"), range(3))
            == ["0x1"] * 3
        )
        with pytest.raises(runtime.Limit):
            mainnet.rpc("https://node.invalid", "eth_chainId")
    assert len(calls) == meter.calls == 3
    assert meter.received == len(body) * 3
    assert mainnet.rpc("https://node.invalid", "eth_chainId") == "0x1"
    assert meter.calls == 3


def test_expired_budget_never_starts_a_request(monkeypatch):
    monkeypatch.setattr(mainnet, "urlopen", lambda *a, **kw: pytest.fail("unexpected RPC"))
    with runtime.Meter(seconds=0), pytest.raises(runtime.Limit) as error:
        mainnet.rpc("https://node.invalid", "eth_chainId")
    assert error.value.code == 504


def test_web_reads_are_bounded_and_count_failures(monkeypatch):
    sizes = []

    class Body(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            return super().read(size)

    monkeypatch.setattr(mainnet, "urlopen", lambda *a, **kw: Body(b"0" * 2048))
    with runtime.Meter(max_bytes=512) as meter, pytest.raises(runtime.Limit):
        mainnet.rpc("https://node.invalid", "eth_getLogs")
    assert sizes == [513] and meter.received == 513
    with runtime.Meter() as meter, pytest.raises(mainnet.RPCFailure):
        mainnet.rpc("https://node.invalid", "eth_call")
    assert meter.calls == 1 and meter.received == 2048


def test_costs_require_rates_for_every_consumed_resource():
    money = runtime.estimate
    usage = {"elapsedMs": 1500, "rpcCalls": 250}
    assert money(usage) is None
    assert money(usage, per_hour=Decimal("0.36")) is None
    assert money(usage, per_hour=Decimal("0.36"), per_thousand=Decimal("0.4")) == Decimal(
        "0.10015"
    )
    assert money(dict(usage, rpcCalls=0), per_hour=Decimal("0.36")) == Decimal("0.00015")
    for bad in ("-1", "NaN", "Infinity"):
        with pytest.raises(ValueError):
            money(usage, per_hour=Decimal(bad))


def test_measurements_only_contain_aggregate_counters():
    stats = runtime.Stats()
    with runtime.Meter() as meter:
        meter.begin_call()
        meter.add_bytes(24)
        time.sleep(0.002)
    stats.finish("sandbox", 200, meter.usage())
    stats.finish("sandbox", 502, meter.usage())
    stats.finish("sample", 429)
    sample = stats.snapshot()
    assert sample["sandbox"]["total"] == 2 and sample["sandbox"]["ok"] == 1
    assert sample["sandbox"]["rpcCalls"] == 2 and sample["sandbox"]["rpcBytes"] == 48
    assert sample["sandbox"]["elapsedMs"] >= 2 and sample["sample"]["busy"] == 1
    assert "0x" not in json.dumps(sample)
    sample["sandbox"]["total"] = 42
    assert stats.snapshot()["sandbox"]["total"] == 2
    with pytest.raises(ValueError):
        stats.finish("0x" + "a" * 40, 400)


def test_worker_interrupts_are_not_reported_as_free():
    stats = runtime.Stats()
    usage = {"elapsedMs": 500, "rpcCalls": 0, "rpcBytes": 0, "incomplete": 1}
    stats.finish("sandbox", 504, usage)
    measured = stats.snapshot()["sandbox"]
    assert measured["incomplete"] == 1
    assert (
        runtime.estimate(measured, per_hour=Decimal("0.5"), per_thousand=Decimal("10")) is None
    )


def test_interrupted_web_read_retries_same_node_payload_and_consumes_budget(monkeypatch):
    import ssl
    from urllib.error import URLError

    reads = []

    def read(req, timeout):
        reads.append((req.full_url, req.data))
        if len(reads) < 3:
            raise URLError(ssl.SSLEOFError("interrupted transport"))
        return io.BytesIO(b'{"jsonrpc":"2.0","id":1,"result":"0x42"}')

    monkeypatch.setattr(mainnet, "urlopen", read)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    with runtime.Meter(max_calls=3) as meter:
        result = mainnet.rpc(
            "https://node.invalid", "eth_getBalance", "0x" + "ab" * 20, {"blockHash": "0x42"}
        )
    assert result == "0x42" and meter.calls == len(reads) == 3
    assert reads[0] == reads[1] == reads[2]
    reads.clear()
    with runtime.Meter(max_calls=1) as meter, pytest.raises(runtime.Limit):
        mainnet.rpc("https://node.invalid", "eth_chainId")
    assert len(reads) == meter.calls == 1


def test_retry_is_bounded_and_never_replays_a_write_or_certificate_error(monkeypatch):
    import ssl
    from urllib.error import URLError

    monkeypatch.setattr(time, "sleep", lambda _: None)

    def interrupt(req, timeout):
        raise URLError(error)

    monkeypatch.setattr(mainnet, "urlopen", interrupt)
    for method, error, expected in [
        ("eth_call", ConnectionResetError(), 3),
        ("eth_chainId", ssl.SSLCertVerificationError(), 1),
        ("eth_sendRawTransaction", ConnectionResetError(), 1),
    ]:
        with runtime.Meter() as meter, pytest.raises(mainnet.RPCFailure):
            mainnet.rpc("https://node.invalid", method)
        assert meter.calls == expected
