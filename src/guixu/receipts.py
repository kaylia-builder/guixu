"""Included frame receipts under EIP-8141 at 2a8d5a46, without EVM replay."""

from dataclasses import dataclass

from .protocol import Frame, FrameReceipt, Mode

ATOMIC = 0x04
APPROVAL = 0x03
STATUS = {0: "FAILED", 1: "SUCCEEDED", 2: "SKIPPED"}


@dataclass(frozen=True)
class Outcome:
    execution_status: str
    batch_start: int | None
    rollback_scope: str
    failed_at: int | None


def analyze(frames: tuple[Frame, ...], receipts: list[FrameReceipt]) -> list[Outcome]:
    """Infer rollback from frame order and status, never from top-level RPC status.

    Each set atomic flag links this frame to the next. The first clear flag
    terminates the group and belongs to it, even when that frame was skipped.
    """
    if not frames or len(frames) != len(receipts):
        raise ValueError("expected one receipt per frame")
    outcomes = []
    start = 0
    while start < len(frames):
        end = start
        while frames[end].flags & ATOMIC:
            end += 1
            if end == len(frames):
                raise ValueError("unterminated atomic batch")
        batch = start if end > start else None
        failure = None
        for i in range(start, end + 1):
            frame, receipt = frames[i], receipts[i]
            if frame.flags & ~(APPROVAL | ATOMIC):
                raise ValueError(f"frame {i}: unsupported flags")
            if batch is not None and (
                frame.mode not in (Mode.DEFAULT, Mode.SENDER) or frame.flags & APPROVAL
            ):
                raise ValueError(f"frame {i}: invalid batch member")
            if frame.mode in (Mode.PROOF, Mode.VERIFY) and receipt.status != 1:
                raise ValueError(f"frame {i}: invalid included validation receipt")
            if receipt.status not in STATUS or (receipt.status == 2) != (failure is not None):
                raise ValueError(f"frame {i}: inconsistent skip sequence")
            if receipt.status == 0:
                failure = i

        # A later failure discards even the successful prefix's logs and state gas.
        for i in range(start, end + 1):
            receipt = receipts[i]
            if failure is not None and (receipt.logs or receipt.state):
                raise ValueError(f"frame {i}: discarded effects present in receipt")
            if receipt.status == 2:
                if receipt.execution:
                    raise ValueError(f"frame {i}: skipped frame consumed gas")
                scope = "NOT_EXECUTED"
            elif failure is None:
                scope = "NONE"
            else:
                scope = "BATCH" if batch is not None else "FRAME"
            outcomes.append(Outcome(STATUS[receipt.status], batch, scope, failure))
        start = end + 1
    return outcomes
