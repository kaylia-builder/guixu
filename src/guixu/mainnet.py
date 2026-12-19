"""Read a mainnet account at one block and verify its EIP-1186 proofs."""

import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import rlp
from trie import HexaryTrie

from .protocol import digest, qty, raw


class CallReverted(ValueError):
    """An explicit eth_call revert with return data, never an RPC outage."""

    def __init__(self, data):
        raw(data)
        super().__init__("eth_call reverted")
        self.data = data


def rpc(url, method, *params):
    """Do not persist the endpoint or print provider keys on transport errors."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("use an HTTP(S) Ethereum RPC endpoint")
    request = Request(
        url,
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        {"Content-Type": "application/json", "User-Agent": "guixu/0.0.1"},
    )
    try:
        with urlopen(request, timeout=45) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise ValueError(f"{method}: HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise ValueError(f"{method}: RPC unavailable or invalid response") from exc
    if not isinstance(data, dict) or data.get("id") != 1 or data.get("jsonrpc") != "2.0":
        raise ValueError(f"{method}: invalid JSON-RPC envelope")
    error = data.get("error")
    if (
        method == "eth_call"
        and isinstance(error, dict)
        and error.get("code") == 3
        and isinstance(error.get("data"), str)
    ):
        raise CallReverted(error["data"])
    if error or data.get("result") is None:
        raise ValueError(f"{method} failed at pinned block. Check RPC support and history.")
    return data["result"]


def word(value):
    number = int(value, 16) if value.startswith("0x") else int(value)
    if not 0 <= number < 2**256:
        raise ValueError("slot outside uint256")
    return "0x" + number.to_bytes(32, "big").hex()


# Mainnet header in consensus order since Prague. A new header layout must
# be explicitly supported or its recomputed hash will fail to match.
HEADER = (
    "parentHash sha3Uncles miner stateRoot transactionsRoot receiptsRoot logsBloom "
    "difficulty number gasLimit gasUsed timestamp extraData mixHash nonce baseFeePerGas "
    "withdrawalsRoot blobGasUsed excessBlobGas parentBeaconBlockRoot requestsHash"
).split()
QUANTITIES = {
    "difficulty",
    "number",
    "gasLimit",
    "gasUsed",
    "timestamp",
    "baseFeePerGas",
    "blobGasUsed",
    "excessBlobGas",
}


def verify_header(header, expected_hash=None):
    fields = [(qty if k in QUANTITIES else raw)(header[k]) for k in HEADER]
    block_hash = raw(header["hash"], 32)
    if digest(rlp.encode(fields)) != block_hash:
        raise ValueError("block header hash mismatch or unsupported header layout")
    if expected_hash is not None and block_hash != raw(expected_hash, 32):
        raise ValueError("block differs from expected hash")


def capture(url, address, block, slots, expected_hash=None):
    raw(address, 20)
    address = address.lower()
    keys = sorted({word(s) for s in slots})
    tag = "finalized" if block == "finalized" else hex(int(word(block), 16))
    if qty(rpc(url, "eth_chainId")) != 1:
        raise ValueError("expected Ethereum mainnet (chain ID 1)")
    head = rpc(url, "eth_getBlockByNumber", tag, False)
    header = {k: head[k] for k in [*HEADER, "hash"]}
    verify_header(header, expected_hash)
    if tag != "finalized" and qty(header["number"]) != qty(tag):
        raise ValueError("RPC returned a different block number")
    ref = {"blockHash": header["hash"], "requireCanonical": True}

    def read(method, *extra):
        return rpc(url, method, address, *extra, ref)

    return {
        "chainId": 1,
        "header": header,
        "address": address,
        "proof": read("eth_getProof", keys),
        "balance": read("eth_getBalance"),
        "nonce": read("eth_getTransactionCount"),
        "code": read("eth_getCode"),
        "storage": {k: read("eth_getStorageAt", hex(int(k, 16))) for k in keys},
    }


def proven(root, key, nodes):
    try:
        decoded = [rlp.decode(raw(node)) for node in nodes]
        return HexaryTrie.get_from_proof(root, digest(key), decoded)
    except Exception as exc:
        # Malformed trie paths and invalid RLP raise different library errors.
        raise ValueError("invalid or incomplete trie proof") from exc


def verified_alloc(snapshot, expected_hash=None):
    """Validate the account leaf, bytecode and each selected storage leaf."""
    if snapshot["chainId"] != 1:
        raise ValueError("expected Ethereum mainnet")
    header = snapshot["header"]
    verify_header(header, expected_hash)
    address = raw(snapshot["address"], 20)
    proof = snapshot["proof"]
    if address != raw(proof["address"], 20):
        raise ValueError("account address mismatch")
    balance, nonce = qty(snapshot["balance"]), qty(snapshot["nonce"])
    code = raw(snapshot["code"])
    storage_root = raw(proof["storageHash"], 32)
    if balance != qty(proof["balance"]) or nonce != qty(proof["nonce"]):
        raise ValueError("balance or nonce differs from eth_getProof")
    if digest(code) != raw(proof["codeHash"], 32):
        raise ValueError("code hash mismatch")
    leaf = proven(raw(header["stateRoot"], 32), address, proof["accountProof"])
    if not leaf:
        raise ValueError("account absent at this block, nothing to restore")
    if leaf != rlp.encode([nonce, balance, storage_root, digest(code)]):
        raise ValueError("account proof does not match block state root")

    storage = {}
    for entry in proof["storageProof"]:
        key = word(entry["key"])
        if key not in snapshot["storage"] or key in storage:
            raise ValueError("unexpected or duplicate storage key")
        value = raw(snapshot["storage"][key], 32)
        number = int.from_bytes(value, "big")
        if qty(entry["value"]) != number:
            raise ValueError("storage value differs from eth_getProof")
        leaf = proven(storage_root, raw(key, 32), entry["proof"])
        if leaf != (rlp.encode(number) if number else b""):
            raise ValueError("storage proof mismatch")
        storage[key] = "0x" + value.hex()
    if set(storage) != set(snapshot["storage"]):
        raise ValueError("missing storage proof")
    return {
        "0x" + address.hex(): {
            "balance": hex(balance),
            "nonce": hex(nonce),
            "code": "0x" + code.hex(),
            "storage": storage,
        }
    }
