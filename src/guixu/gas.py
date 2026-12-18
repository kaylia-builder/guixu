"""Receipt-assisted settlement, without assuming a missing storage refund is zero."""

from dataclasses import dataclass

from .protocol import Frame, FrameReceipt, Mode, Transaction

BASE = 12_000
PER_FRAME = 475
TRANSFER = 6_000
FLOOR_BYTE = 64
TOKEN_COST = 4
REFUND_QUOTIENT = 5


def data_cost(frame: Frame) -> int:
    # Proof bytes beyond the claim cost four tokens each, including zero bytes.
    regular = frame.data[:64] if frame.mode == Mode.PROOF else frame.data
    return TOKEN_COST * (4 * len(frame.data) - 3 * regular.count(0))


@dataclass(frozen=True)
class Settlement:
    content_bytes: int
    data_cost: int
    transfer_cost: int
    intrinsic: int
    frame_execution: int
    state: int
    before_refund: int
    floor: int
    minimum: int
    maximum: int

    @property
    def total(self):
        return self.minimum if self.minimum == self.maximum else None

    def verdict(self, observed: int) -> str:
        if not self.minimum <= observed <= self.maximum:
            return "FAIL"
        return "PASS" if self.total is not None else "INCONCLUSIVE"


def settle(
    tx: Transaction, receipts: list[FrameReceipt], *, refund_counter: int | None = None
) -> Settlement:
    """Use per-frame meters only. Transaction gasUsed is held out for comparison."""
    if refund_counter is not None and refund_counter < 0:
        raise ValueError("negative refund counter")
    for f, r in zip(tx.frames, receipts, strict=True):
        if r.execution > f.execution or r.state > f.state:
            raise ValueError("frame gas exceeds declared limits")
        if f.mode == Mode.PROOF and (r.execution != f.execution or r.status != 1):
            raise ValueError("invalid included proof receipt")
    size = sum(f.size for f in tx.frames)
    data = sum(map(data_cost, tx.frames))
    transfer = sum(TRANSFER for f in tx.frames if f.value and f.target not in (None, tx.sender))
    intrinsic = BASE + PER_FRAME * len(tx.frames) + data + transfer
    execution = sum(r.execution for r in receipts)
    state = sum(r.state for r in receipts)
    before = intrinsic + execution + state
    floor = BASE + FLOOR_BYTE * size
    cap = before // REFUND_QUOTIENT

    def total(refund: int) -> int:
        return max(before - min(refund, cap) - state, floor) + state

    minimum = total(cap if refund_counter is None else refund_counter)
    maximum = total(0 if refund_counter is None else refund_counter)
    return Settlement(
        size, data, transfer, intrinsic, execution, state, before, floor, minimum, maximum
    )


def entry_only_transfer(tx: Transaction, receipts: list[FrameReceipt], coinbase: bytes) -> bool:
    """Sufficient (not necessary) proof that no storage refund could accrue.

    A native proof has isolated warmth. A sender VERIFY spending exactly the
    warm access cost cannot warm another account. A fresh, non-system target
    then costs the full cold charge on entry. No execution gas remains for SSTORE.
    """
    from .protocol import SECP

    if len(tx.frames) != 3 or len(receipts) != 3:
        return False
    proof, verify, send = tx.frames
    return (
        proof.mode == Mode.PROOF
        and proof.target == SECP
        and verify.mode == Mode.VERIFY
        and verify.target is None
        and verify.flags == 3
        and not verify.data
        and not verify.value
        and send.mode == Mode.SENDER
        and not send.flags
        and not send.data
        and send.value > 0
        and send.target not in (None, tx.sender, coinbase)
        and int.from_bytes(send.target, "big") > 0xFFFF
        and all(r.status == 1 and not r.state for r in receipts)
        and receipts[1].execution == 100
        and receipts[2].execution == 3000
    )
