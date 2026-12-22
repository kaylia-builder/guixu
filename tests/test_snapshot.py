"""Offline wallet import, including real EELS and synthetic low-balance proofs."""

import json
import sys
from pathlib import Path

import pytest
import rlp
from trie import HexaryTrie

from guixu import cli, mainnet, portfolio, sandbox, snapshot
from guixu.protocol import digest, qty, raw

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "fixtures/mainnet/26667143/wallet.json"
EVM = ROOT / ".guixu/eels/.venv/bin/ethereum-spec-evm"
integration = pytest.mark.skipif(not EVM.is_file(), reason="run scripts/setup_eels.sh")
ADDRESS = "0x" + "ab" * 20
TOKEN = "0x" + "cd" * 20
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
HEIGHT = 26667143
LOW = 186248373884359


def save(path, data):
    path.write_text(json.dumps(data))


def proof_nodes(trie, key):
    return ["0x" + rlp.encode(node).hex() for node in trie.get_proof(digest(raw(key)))]


def make_bundle(path, balance=LOW):
    """Synthetic state. Both token contracts return SLOAD(0), including a proven zero."""
    (path / "contracts").mkdir(parents=True)
    (path / "views").mkdir()
    state = HexaryTrie({})
    accounts = {}
    for address, amount in [(ADDRESS, None), (WETH, 0), (TOKEN, 37)]:
        wallet = address == ADDRESS
        code = "0x" if wallet else "0x60005460005260206000f3"
        nonce, wei = (8, balance) if wallet else (1, 0)
        slots = HexaryTrie({})
        slot = mainnet.word("0")
        if amount:
            slots[digest(raw(slot))] = rlp.encode(amount)
        code_hash = digest(raw(code))
        state[digest(raw(address))] = rlp.encode([nonce, wei, slots.root_hash, code_hash])
        fields = {"address": address, "balance": hex(wei), "nonce": hex(nonce)}
        proof = dict(
            fields,
            codeHash="0x" + code_hash.hex(),
            storageHash="0x" + slots.root_hash.hex(),
            storageProof=[],
        )
        storage = {}
        if not wallet:
            storage[slot] = mainnet.word(str(amount))
            proof["storageProof"].append(
                {"key": slot, "value": hex(amount), "proof": proof_nodes(slots, slot)}
            )
        accounts[address] = dict(fields, chainId=1, code=code, storage=storage, proof=proof)
    header = portfolio.read(SAMPLE)["header"]
    header["stateRoot"] = "0x" + state.root_hash.hex()
    fields = [(qty if k in mainnet.QUANTITIES else raw)(header[k]) for k in mainnet.HEADER]
    header["hash"] = "0x" + digest(rlp.encode(fields)).hex()
    for address, entry in accounts.items():
        entry["proof"]["accountProof"] = proof_nodes(state, address)
        dest = "wallet.json" if address == ADDRESS else f"contracts/{address}.json"
        save(path / dest, dict(entry, header=header))
    plan = []
    for i, (target, value) in enumerate([(WETH, "0"), (TOKEN, "37")]):
        # Identical labels deliberately cannot establish membership in the default plan.
        query = {"label": "WETH", "to": target, "data": "0x70a08231" + ADDRESS[2:].zfill(64)}
        plan.append(query)
        save(
            path / f"views/{i}.json",
            dict(
                query,
                caller=ADDRESS,
                blockHash=header["hash"],
                value=mainnet.word(value),
                expected_revert=False,
            ),
        )
    save(path / "plan.json", plan)
    return header["hash"]


def check(source, block_hash, address=ADDRESS, height=HEIGHT):
    return snapshot.check_snapshot(
        source, address, height, block_hash, EVM, source.parent / "checked"
    )


@integration
def test_public_wallet_only_cli(monkeypatch, tmp_path, capsys):
    wallet = portfolio.read(SAMPLE)
    dest = tmp_path / "import"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "guixu",
            "check-snapshot",
            str(SAMPLE),
            "--address",
            wallet["address"],
            "--block",
            str(HEIGHT),
            "--expect-hash",
            wallet["header"]["hash"],
            "--evm",
            str(EVM),
            "--out",
            str(dest),
        ],
    )
    assert cli.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report == portfolio.read(dest / "report.json")
    assert report["initial_balance_wei"] == {
        "snapshot": "818302370443491800",
        "eels": "818302370443491800",
    }
    assert report["checks"] == []
    assert report["verification"]["listed_calls"] == "UNVERIFIED"
    assert "UNLISTED_ASSETS" in {item["reason"] for item in report["uncovered_items"]}
    assert cli.main() == 1
    assert "new output" in capsys.readouterr().err


@pytest.fixture
def bundle(tmp_path):
    return tmp_path / "bundle"


@integration
@pytest.mark.parametrize("balance", [LOW, 0, 20999])
def test_import_does_not_fund_transfer_or_gas(bundle, balance):
    block_hash = make_bundle(bundle, balance)
    report = check(bundle, block_hash)
    dest = bundle.parent / "checked"
    payload = portfolio.read(dest / "input.json")
    output = portfolio.read(dest / "sandbox.json")
    assert int(payload["alloc"][ADDRESS]["balance"], 16) == balance
    actual = int(output["alloc"][ADDRESS]["balance"], 16)
    assert actual == balance < 10**16
    assert actual < 21000 * 10**10  # illustrative gas budget, no transaction
    assert int(output["alloc"][ADDRESS]["nonce"], 16) == 8
    assert output["result"]["receipts"] == []
    assert report["initial_balance_wei"] == {"snapshot": str(balance), "eels": str(balance)}
    assert report["environment"] == "REAL_ACCOUNT_SIMULATION"
    assert report["verification"]["initial_state"] == "VERIFIED"
    assert report["verification"]["old_key_authorization"] == "UNVERIFIED"
    assert report["verification"]["conditional_simulation"] == "NOT_RUN"
    assert report["block"] == HEIGHT and report["blockHash"] == block_hash
    assert report["address"] == ADDRESS
    default, manual = report["checks"]
    assert default["source"] == "DEFAULT" and default["balance_check"]["balance_raw"] == "0"
    assert manual["source"] == "MANUAL" and manual["balance_check"]["balance_raw"] == "37"
    assert manual["mainnet"]["value"] == manual["sandbox"]["value"] == mainnet.word("37")
    assert report["matched"] == 2
    assert report["verification"]["listed_calls"] == "VERIFIED"
    gaps = report["uncovered_items"]
    assert any(g.get("to") == TOKEN and g["reason"] == "NOT_IN_DEFAULT_PLAN" for g in gaps)
    assert any(g.get("label") == "USDC" and g["reason"] == "NOT_QUERIED" for g in gaps)


@pytest.mark.parametrize(
    "issue",
    [
        "address",
        "height",
        "hash",
        "caller",
        "blockHash",
        "blockNumber",
        "chainId",
        "owner",
        "contract_height",
        "balance",
    ],
)
def test_reject_mixed_inputs_before_engine(bundle, issue, monkeypatch):
    block_hash = make_bundle(bundle)
    view = bundle / "views/1.json"
    if issue in ("caller", "blockHash", "blockNumber", "chainId"):
        value = {
            "chainId": 10,
            "caller": TOKEN,
            "blockHash": "0x" + "11" * 32,
            "blockNumber": hex(HEIGHT + 1),
        }
        save(view, dict(portfolio.read(view), **{issue: value[issue]}))
    if issue == "owner":
        plan = portfolio.read(bundle / "plan.json")
        plan[1]["data"] = "0x70a08231" + TOKEN[2:].zfill(64)
        save(bundle / "plan.json", plan)
        save(view, dict(portfolio.read(view), data=plan[1]["data"]))
    if issue == "contract_height":
        path = bundle / f"contracts/{TOKEN}.json"
        obj = portfolio.read(path)
        obj["header"]["number"] = hex(HEIGHT + 1)
        save(path, obj)
    if issue == "balance":
        path = bundle / "wallet.json"
        save(path, dict(portfolio.read(path), balance="0x1"))
    monkeypatch.setattr(sandbox, "import_alloc", lambda *_: pytest.fail("unexpected import"))
    with pytest.raises(ValueError):
        check(
            bundle,
            "0x" + "00" * 32 if issue == "hash" else block_hash,
            TOKEN if issue == "address" else ADDRESS,
            HEIGHT + (issue == "height"),
        )
    assert not (bundle.parent / "checked").exists()


@integration
@pytest.mark.parametrize("missing", [False, True])
def test_wrong_reference_or_missing_proof_is_not_a_verified_balance(bundle, missing):
    block_hash = make_bundle(bundle)
    if missing:
        path = bundle / f"contracts/{TOKEN}.json"
        contract = portfolio.read(path)
        contract["proof"]["storageProof"] = []
        save(path, dict(contract, storage={}))
    else:
        path = bundle / "views/1.json"
        save(path, dict(portfolio.read(path), value=mainnet.word("99")))
    report = check(bundle, block_hash)
    row = report["checks"][1]
    assert report["verification"]["listed_calls"] == "MISMATCH"
    assert report["mismatched"] == 1 and row["status"] == "MISMATCH"
    assert "balance_check" not in row
    assert row["sandbox"]["value"] == (None if missing else mainnet.word("37"))
    reason = "MISSING_STATE" if missing else "MISMATCH"
    assert any(
        g.get("to") == TOKEN and g["reason"] == reason for g in report["uncovered_items"]
    )


@pytest.mark.parametrize("issue", ["balance", "nonce", "storage", "code", "activity", "root"])
def test_reject_corrupted_import(bundle, issue, monkeypatch):
    from copy import deepcopy

    block_hash = make_bundle(bundle)

    def corrupt(engine, header, alloc):
        result = {
            "gasUsed": "0x0",
            "receipts": [],
            "rejected": [],
            "stateRoot": header["stateRoot"],
        }
        output = deepcopy(alloc)
        if issue == "activity":
            result["gasUsed"] = "0x1"
        elif issue == "root":
            result["stateRoot"] = "0x" + "00" * 32
        elif issue == "storage":
            output[TOKEN]["storage"] = {}
        else:
            output[ADDRESS][issue] = "0x01"
        return {"alloc": output, "result": result}

    monkeypatch.setattr(sandbox, "import_alloc", corrupt)
    with pytest.raises(ValueError, match="sandbox|activity"):
        check(bundle, block_hash)


@pytest.mark.parametrize(
    ("data", "error", "value", "status"),
    [
        ("0x70a08231" + ADDRESS[2:].zfill(64), "Revert", "0x", "UNVERIFIED_REVERT"),
        ("0x70a08231" + ADDRESS[2:].zfill(64), None, "0x", "UNVERIFIED_EMPTY"),
        ("0x70a08231" + ADDRESS[2:].zfill(64), None, "0x00", "UNVERIFIED_FORMAT"),
        ("0xdeadbeef" + TOKEN[2:].zfill(64), None, mainnet.word("5"), "UNVERIFIED_QUERY"),
    ],
)
def test_matching_bytes_alone_do_not_prove_an_asset(data, error, value, status):
    view = {
        "label": "manual",
        "to": TOKEN,
        "data": data,
        "expected_revert": bool(error),
        "value": value,
    }
    checks, gaps = snapshot.compare_queries(
        ADDRESS, [view], [{"value": value, "error": error}], {TOKEN: {"code": "0x6000"}}
    )
    assert checks[0]["status"] == status
    assert checks[0].get("balance_check", {}).get("balance_raw") is None
    assert any(g.get("to") == TOKEN and g["reason"] == status for g in gaps)
