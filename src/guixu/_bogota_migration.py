"""Run an ephemeral Bogota migration using the pinned EELS test wallet and signers."""

import json
import secrets
import signal
import sys
from io import StringIO
from pathlib import Path

from execution_testing import (
    EOA,
    Address,
    AuthorizationTuple,
    Bytes,
    Frame,
    FrameFlag,
    Hash,
    Initcode,
    LeanSphincsKey,
    Transaction,
    compute_create_address,
)
from execution_testing.evm_tools import main as evm
from execution_testing.forks import Bogota

# Only the contract bytecode comes from the upstream migration fixture.
# Neither the upstream account nor its fixed signing key is used.
EELS = Path(sys.prefix).parent
sys.path.append(str(EELS))
from tests.bogota.eip7851_code_controlled_delegation.test_migration import WALLET  # noqa: E402

CHAIN = 31337
AMOUNT = 10**16
RECIPIENT = Address(0xBEEFCAFE)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def normal(sender, nonce, **fields):
    return Transaction(
        chain_id=CHAIN,
        sender=sender,
        nonce=nonce,
        gas_limit=1_000_000,
        max_fee_per_gas=7,
        max_priority_fee_per_gas=0,
        **fields,
    )


def framed(sender, nonce, frames):
    return Transaction(
        chain_id=CHAIN, sender=sender, nonce=nonce, frames=frames
    ).resolve_frames(Bogota, pin_total_gas=False)


def send(sender, nonce, signer):
    return framed(
        sender,
        nonce,
        [
            Frame.proof(signer),
            Frame.verify(gas_limit=60_000),
            Frame.sender(
                target=RECIPIENT, value=AMOUNT, gas_limit=200_000, state_gas_limit=200_000
            ),
        ],
    )


def migrate(sender, nonce, wallet, key, *, self_proof=True):
    # Match the upstream wallet's possession challenge, plus a separate
    # signature over this transaction for the post-switch check.
    target = Hash(wallet, left_padding=True)
    challenge = Bytes(Hash(sender, left_padding=True) + target).keccak256()
    proofs = [Frame.proof(sender), Frame.proof(key, msg=challenge)]
    if self_proof:
        proofs.append(Frame.proof(key))
    return framed(
        sender,
        nonce,
        [
            *proofs,
            Frame.verify(gas_limit=60_000),
            Frame.sender(
                data=bytes(key) + target,
                flags=FrameFlag.ATOMIC_BATCH,
                gas_limit=200_000,
                state_gas_limit=200_000,
            ),
            Frame.sender(data=b"\x01", gas_limit=200_000, state_gas_limit=200_000),
        ],
    )


def transition(alloc, tx, height):
    signed = tx.with_signature_and_sender(fork=Bogota)
    wire = signed.model_dump(mode="json", by_alias=True, exclude_none=True)
    check("secretKey" not in wire, "secret material in transaction")
    env = {
        "currentCoinbase": str(Address(0xABCDEF)),
        "currentGasLimit": hex(60_000_000),
        "currentNumber": hex(height),
        "currentTimestamp": hex(1_800_000_000 + height * 12),
        "currentRandom": "0x" + "11" * 32,
        "currentBaseFee": "0x7",
        "currentExcessBlobGas": "0x0",
        "blockHashes": {},
        "withdrawals": [],
        "slotNumber": hex(height),
    }
    args = [
        "t8n",
        "--state.fork",
        "Bogota",
        "--state.chainid",
        str(CHAIN),
        "--state-test",
        "--input.alloc",
        "stdin",
        "--input.env",
        "stdin",
        "--input.txs",
        "stdin",
        "--output.alloc",
        "stdout",
        "--output.result",
        "stdout",
    ]
    # Reuse the worker, but let t8n load a fresh state for each branch.
    source = StringIO(json.dumps({"alloc": alloc, "env": env, "txs": [wire]}))
    output = StringIO()
    signal.alarm(90)
    try:
        check(evm(args, in_file=source, out_file=output) == 0, "t8n failed")
    finally:
        signal.alarm(0)
    result = json.loads(output.getvalue())
    return result["alloc"], result["result"]


def snapshot(alloc, address):
    row = alloc[str(address)]
    storage = {int(k, 16): int(v, 16) for k, v in row.get("storage", {}).items()}
    return {
        "balance_wei": int(row["balance"], 16),
        "nonce": int(row["nonce"], 16),
        "code": row.get("code", "0x"),
        "pq_key_id": hex(storage.get(1, 0)),
        "self_check": storage.get(2, 0),
        "receiver_wei": int(alloc.get(str(RECIPIENT), {}).get("balance", "0x0"), 16),
    }


def experiment():
    sender = EOA(key=secrets.token_bytes(32))
    sponsor = EOA(key=secrets.token_bytes(32))
    key = LeanSphincsKey(secrets.token_bytes(32))
    wallet = compute_create_address(address=sender, nonce=1)
    genesis = {
        str(account): {"balance": hex(balance), "nonce": "0x0", "code": "0x", "storage": {}}
        for account, balance in [(sender, 10**19), (sponsor, 10**18)]
    }
    steps = []

    def step(name, alloc, tx, height):
        if "--events" in sys.argv:
            print(json.dumps({"step": name, "address": str(sender)}), flush=True)
        after, result = transition(alloc, tx, height)
        receipts = result.get("receipts", [])
        receipt = receipts[0] if receipts else {}
        steps.append(
            {
                "name": name,
                "state_root": result["stateRoot"],
                "gas": int(receipt.get("cumulativeGasUsed", "0x0"), 16),
                "rejected": result.get("rejected", []),
                "status": receipt.get("status"),
                "transaction_hash": receipt.get("transactionHash"),
                "receipts": len(receipts),
                "frames": [x["status"] for x in receipt.get("frameReceipts", [])],
                "before": snapshot(alloc, sender),
                "after": snapshot(after, sender),
                "sponsor_before": int(alloc[str(sponsor)]["balance"], 16),
                "sponsor_after": int(after[str(sponsor)]["balance"], 16),
            }
        )
        check(not result.get("blockException"), "block exception")
        return after

    initial = step("old_transfer", genesis, normal(sender, 0, to=RECIPIENT, value=AMOUNT), 1)
    deployed = step(
        "deploy_wallet",
        initial,
        normal(sender, 1, to=None, data=Initcode(deploy_code=WALLET)),
        2,
    )
    check(deployed[str(wallet)]["code"] == "0x" + bytes(WALLET).hex(), "wallet code mismatch")
    delegated = step(
        "delegate",
        deployed,
        normal(
            sender,
            2,
            to=RECIPIENT,
            authorization_list=[
                AuthorizationTuple(chain_id=CHAIN, address=wallet, nonce=3, signer=sender)
            ],
        ),
        3,
    )
    # Independent branches, both consuming nonce 4. The failed self-check
    # reverts only the batched state changes, not the nonce or the fee.
    rollback = step(
        "atomic_rollback", delegated, migrate(sender, 4, wallet, key, self_proof=False), 4
    )
    migrated = step("migrate", delegated, migrate(sender, 4, wallet, key), 4)
    # Use identical signed requests against both branches, at the same nonce.
    legacy = normal(sender, 5, to=RECIPIENT, value=AMOUNT)
    old_frame = send(sender, 5, sender)
    clear = normal(
        sponsor,
        0,
        to=RECIPIENT,
        authorization_list=[
            AuthorizationTuple(chain_id=CHAIN, address=Address(0), nonce=5, signer=sender)
        ],
    )
    for state, prefix in [(rollback, "rollback"), (migrated, "migrated")]:
        step(prefix + "_old_transfer", state, legacy, 5)
        step(prefix + "_old_frame", state, old_frame, 5)
        step(prefix + "_clear", state, clear, 5)
    step("other_pq", migrated, send(sender, 5, LeanSphincsKey(secrets.token_bytes(32))), 5)
    transfer = send(sender, 5, key)
    step("rollback_pq", rollback, transfer, 5)
    step("pq_transfer", migrated, transfer, 5)
    return {
        "chain": CHAIN,
        "address": str(sender),
        "wallet": str(wallet),
        "recipient": str(RECIPIENT),
        "amount_wei": AMOUNT,
        "pq_key_id": hex(int.from_bytes(key, "big")),
        "steps": steps,
    }


if __name__ == "__main__":
    print(json.dumps(experiment()))
