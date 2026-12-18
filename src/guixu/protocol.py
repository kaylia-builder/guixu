"""Frame wire format and hashes, EIP-8141 at 2a8d5a46 only."""

import itertools
import re
from dataclasses import dataclass
from enum import IntEnum

import rlp
from Crypto.Hash import keccak

CHAIN = 705632405
TYPE = b"\x06"
SECP = bytes.fromhex("00" * 18 + "81a1")
LEAN = bytes.fromhex("00" * 18 + "81a3")


class Mode(IntEnum):
    DEFAULT = 0
    VERIFY = 1
    SENDER = 2
    PROOF = 3


def digest(data: bytes) -> bytes:
    return keccak.new(digest_bits=256, data=data).digest()


def raw(value: str, length: int | None = None) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:[a-fA-F0-9]{2})*", value):
        raise ValueError("invalid RPC byte string")
    data = bytes.fromhex(value[2:])
    if length is not None and len(data) != length:
        raise ValueError(f"expected {length} bytes, got {len(data)}")
    return data


def qty(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(
        r"0x(?:0|[1-9a-fA-F][a-fA-F0-9]*)", value
    ):
        raise ValueError(f"invalid RPC quantity {value!r}")
    return int(value, 16)


def field(obj, name, alias):
    if name in obj and alias in obj and obj[name] != obj[alias]:
        raise ValueError(f"conflicting {name} and {alias}")
    return obj[name] if name in obj else obj[alias]


@dataclass(frozen=True)
class Frame:
    mode: Mode
    flags: int
    target: bytes | None
    execution: int
    state: int
    value: int
    data: bytes

    @classmethod
    def parse(cls, obj):
        frame = cls(
            Mode(qty(obj["mode"])),
            qty(obj["flags"]),
            # Geth omits the empty target. Zero addresses still encode as 20 bytes.
            None if obj.get("target") is None else raw(obj["target"], 20),
            qty(field(obj, "executionGas", "gasLimit")),
            qty(field(obj, "stateGas", "stateGasLimit")),
            qty(obj["value"]),
            raw(obj["data"]),
        )
        if frame.mode == Mode.PROOF:
            if len(frame.data) < 64 or frame.flags or frame.state or frame.value:
                raise ValueError("malformed proof frame")
            if frame.target == LEAN:
                if len(frame.data) != 5746 or digest(frame.data[64:100]) != frame.data[:32]:
                    raise ValueError("leanSPHINCS input length or public key hash mismatch")
            if frame.target == SECP and len(frame.data) != 129:
                raise ValueError("secp256k1 input length mismatch")
        return frame

    def fields(self, *, elide=False):
        data = self.data
        if elide and self.mode == Mode.PROOF:
            data = [self.data[:64], len(self.data) - 64]
        return [
            int(self.mode),
            self.flags,
            self.target or b"",
            [self.execution, self.state],
            self.value,
            data,
        ]

    @property
    def size(self):
        return len(rlp.encode(self.fields()))


@dataclass(frozen=True)
class Transaction:
    nonce: int
    sender: bytes
    frames: tuple[Frame, ...]
    max_fee: int
    priority_fee: int
    blobs: tuple[bytes, ...]

    @classmethod
    def parse(cls, obj):
        # The pinned profile requires empty nonceKeys. Geth omits this empty list.
        if (
            qty(obj["type"]) != 6
            or qty(obj["chainId"]) != CHAIN
            or obj.get("nonceKeys", []) != []
        ):
            raise ValueError("expected hegota-devnet-0 type 6 with empty nonceKeys")
        if not isinstance(obj["frames"], list) or not 1 <= len(obj["frames"]) <= 64:
            raise ValueError("invalid frame count")
        frames = tuple(Frame.parse(f) for f in obj["frames"])
        for first, second in itertools.pairwise(frames):
            if first.mode != Mode.PROOF and second.mode == Mode.PROOF:
                raise ValueError("proof frames must precede other frames")
        return cls(
            qty(obj["nonce"]),
            raw(field(obj, "sender", "from"), 20),
            frames,
            qty(field(obj, "maxFee", "maxFeePerGas")),
            qty(obj["maxPriorityFeePerGas"]),
            tuple(raw(h, 32) for h in obj.get("blobVersionedHashes", [])),
        )

    def encode(self, *, elide=False) -> bytes:
        frames = [f.fields(elide=elide) for f in self.frames]
        return TYPE + rlp.encode(
            [
                CHAIN,
                [],
                self.nonce,
                self.sender,
                frames,
                [self.max_fee, self.priority_fee],
                list(self.blobs),
            ]
        )

    @property
    def signature_hash(self):
        return digest(self.encode(elide=True))

    @property
    def witness_hash(self):
        return digest(
            b"".join(digest(f.data[64:]) for f in self.frames if f.mode == Mode.PROOF)
        )

    @property
    def tx_hash(self):
        return digest(TYPE + rlp.encode([self.signature_hash, self.witness_hash]))


def parse_logs(logs):
    """Keep the ordered log payload. RPC indexing metadata is outside the receipt."""
    if not isinstance(logs, list):
        raise ValueError("expected log array")
    return [
        [raw(log["address"], 20), [raw(t, 32) for t in log["topics"]], raw(log["data"])]
        for log in logs
    ]


def logs_bloom(logs) -> int:
    """Ethereum 2048-bit bloom over addresses and indexed topics."""
    bloom = 0
    for address, topics, _ in logs:
        for item in (address, *topics):
            hashed = digest(item)
            for start in (0, 2, 4):
                bit = int.from_bytes(hashed[start : start + 2], "big") & 0x7FF
                bloom |= 1 << bit
    return bloom


@dataclass(frozen=True)
class FrameReceipt:
    status: int
    execution: int
    state: int
    logs: list

    @classmethod
    def parse(cls, obj):
        status = qty(obj["status"])
        if status not in (0, 1, 2):
            raise ValueError("invalid frame status")
        logs = parse_logs(obj["logs"])
        execution = qty(field(obj, "executionGasUsed", "gasUsed"))
        state = qty(obj["stateGasUsed"])
        if status == 2 and (execution or state or logs):
            raise ValueError("skipped frame with effects")
        return cls(status, execution, state, logs)

    def fields(self):
        return [self.status, [self.execution, self.state], self.logs]


def encode_receipt(obj, frames):
    # Top-level RPC status and flattened logs are not part of this receipt payload.
    return TYPE + rlp.encode(
        [qty(obj["cumulativeGasUsed"]), raw(obj["payer"], 20), [fr.fields() for fr in frames]]
    )
