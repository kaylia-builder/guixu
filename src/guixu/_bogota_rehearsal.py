"""Build local-only Bogota frames. Only the temporary PQ key signs anything."""

import json
import secrets
import sys
from pathlib import Path

from execution_testing import (
    EOA,
    LEANSPHINCS_VERIFIER,
    Address,
    Bytes,
    Conditional,
    Frame,
    FrameFlag,
    Hash,
    LeanSphincsKey,
    Op,
    Transaction,
)
from execution_testing.forks import Bogota

sys.path.append(str(Path(sys.prefix).parent))
from tests.bogota.eip7851_code_controlled_delegation.test_migration import (  # noqa: E402
    MIGRATE,
    SIG_HASH,
    WALLET,
    require,
)


def transaction(sender, nonce, frames, base_fee):
    # Bogota reserves both execution and state gas, including the calldata floor.
    budget = Bogota.frame_transaction_intrinsic_cost_calculator()(frames=frames, sender=sender)
    tx = Transaction(
        chain_id=31337,
        sender=sender,
        nonce=nonce,
        frames=frames,
        max_fee=budget * base_fee,
        max_priority_fee_per_gas=0,
    ).resolve_frames(Bogota, pin_total_gas=False)
    signed = tx.with_signature_and_sender(fork=Bogota)
    wire = signed.model_dump(mode="json", by_alias=True, exclude_none=True)
    if "secretKey" in wire:
        raise ValueError("unexpected secret material")
    return {"wire": wire, "gas_limit": budget}


def build(
    address,
    nonce,
    base_fee,
    amount,
    small_amount,
    migration_gas_limit,
    self_check_gas=200_000,
    calls=None,
):
    sender = EOA(address=address)
    key = LeanSphincsKey(secrets.token_bytes(32))
    # The assumed authorization binds only this account and temporary key.
    # MIGRATE switches to the unmodified upstream WALLET before the self-check.
    entry = Conditional(
        condition=Op.ISZERO(Op.CALLDATASIZE),
        if_true=(
            require(Op.EQ(Op.ADDRESS, int.from_bytes(sender, "big")))
            + require(Op.HASCLAIM(LEANSPHINCS_VERIFIER, int.from_bytes(key, "big"), SIG_HASH))
            + Op.APPROVE(0, 0, FrameFlag.APPROVE_EXECUTION | FrameFlag.APPROVE_PAYMENT)
        ),
        if_false=MIGRATE,
    )
    wallet = Address(Bytes(WALLET).keccak256()[-20:])
    bootstrap = Address(Bytes(entry).keccak256()[-20:])
    target = Hash(wallet, left_padding=True)
    challenge = Bytes(Hash(sender, left_padding=True) + target).keccak256()
    migrate = [
        Frame.proof(key, msg=challenge),
        Frame.proof(key),
        Frame.verify(gas_limit=60_000),
        Frame.sender(
            data=bytes(key) + target,
            flags=FrameFlag.ATOMIC_BATCH,
            gas_limit=migration_gas_limit,
            state_gas_limit=200_000,
        ),
        Frame.sender(data=b"\x01", gas_limit=self_check_gas, state_gas_limit=200_000),
    ]
    rollback = migrate[:-1] + [Frame.sender(data=b"\x01", gas_limit=1, state_gas_limit=200_000)]
    recipient = Address(0xBEEFCAFE)

    def probe(value):
        frames = [
            Frame.proof(key),
            Frame.verify(gas_limit=60_000),
            Frame.sender(
                target=recipient, value=value, gas_limit=200_000, state_gas_limit=200_000
            ),
        ]
        return transaction(sender, nonce + 1, frames, base_fee)

    def asset_tx(call):
        frames = [
            Frame.proof(key),
            Frame.verify(gas_limit=60_000),
            Frame.sender(
                target=Address(call["target"]),
                data=Bytes(call["data"]),
                flags=FrameFlag.ATOMIC_BATCH if call["rollback"] else FrameFlag(0),
                gas_limit=300_000,
                state_gas_limit=500_000,
            ),
        ]
        if call["rollback"]:
            frames.append(Frame.sender(data=b"\x01", gas_limit=1, state_gas_limit=200_000))
        return transaction(sender, nonce + call["offset"], frames, base_fee)

    return {
        "assets": {name: asset_tx(call) for name, call in (calls or {}).items()},
        "bootstrap": str(bootstrap),
        "wallet": str(wallet),
        "recipient": str(recipient),
        "contracts": {str(bootstrap): str(Bytes(entry)), str(wallet): str(Bytes(WALLET))},
        "pq_key_id": hex(int.from_bytes(key, "big")),
        "migration": transaction(sender, nonce, migrate, base_fee),
        "rollback": transaction(sender, nonce, rollback, base_fee),
        "native_probe": probe(amount),
        "small_probe": probe(small_amount),
        "minimum_probe": probe(1),
    }


if __name__ == "__main__":
    json.dump(build(**json.load(sys.stdin)), sys.stdout)
