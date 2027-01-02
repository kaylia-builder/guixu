"""Offline EELS worker. Run with the pinned EELS interpreter, never GUIXU's."""

import json
import sys

from ethereum.crypto.hash import keccak256
from ethereum.forks.bogota import vm
from ethereum.forks.bogota.block_access_lists import BlockAccessListBuilder
from ethereum.forks.bogota.fork_types import ExecutionGas, StateGas
from ethereum.forks.bogota.state_tracker import BlockState, TransactionState
from ethereum.forks.bogota.vm.interpreter import process_top_level
from ethereum.state import Account, Address
from ethereum.trace import OpStart, set_evm_trace
from ethereum_types.bytes import Bytes, Bytes32
from ethereum_types.numeric import U64, U256, Uint


def binary(value):
    return Bytes.fromhex(value[2:])


class MissingRead(KeyError):
    def __init__(self, address, key=None):
        self.request = {"address": "0x" + address.hex()}
        if key is not None:
            self.request["slot"] = "0x" + key.hex()
        kind = "slot" if key is not None else "account"
        super().__init__(f"missing {kind} " + " ".join(self.request.values()))


class ProvenState:
    """Only permit reads of the exact data supplied by verified proofs."""

    def __init__(self, alloc):
        self.accounts = {}
        self.code = {}
        self.slots = {}
        for key, row in alloc.items():
            address = Address(binary(key))
            code = binary(row["code"])
            code_hash = keccak256(code)
            self.accounts[address] = Account(
                nonce=Uint(int(row["nonce"], 16)),
                balance=U256(int(row["balance"], 16)),
                code_hash=code_hash,
            )
            self.code[code_hash] = code
            for slot, value in row["storage"].items():
                self.slots[address, Bytes32(binary(slot))] = U256(int(value, 16))

    def get_account_optional(self, address):
        if address not in self.accounts:
            raise MissingRead(address)
        return self.accounts[address]

    def get_code(self, code_hash):
        return self.code[code_hash]

    def get_storage(self, address, key):
        if (address, key) not in self.slots:
            raise MissingRead(address, key)
        return self.slots[address, key]


def run(state, header, caller, query, *, probe=False):
    # Fresh call context for each view. Never commit intermediate changes.
    block = vm.BlockEnvironment(
        chain_id=U64(31337 if probe else 1),
        state=BlockState(pre_state=state),
        block_gas_limit=Uint(int(header["gasLimit"], 16)),
        block_hashes=[],
        coinbase=Address(binary(header["miner"])),
        number=Uint(int(header["number"], 16)),
        base_fee_per_gas=Uint(int(header["baseFeePerGas"], 16)),
        time=U256(int(header["timestamp"], 16)),
        prev_randao=Bytes32(binary(header["mixHash"])),
        excess_blob_gas=U64(int(header["excessBlobGas"], 16)),
        parent_beacon_block_root=Bytes32(binary(header["parentBeaconBlockRoot"])),
        block_access_list_builder=BlockAccessListBuilder(),
        slot_number=U64(0),
    )
    tx_state = TransactionState(parent=block.state)
    gas = Uint(2_000_000)
    context = vm.TopLevelContext(
        recipient=Address(binary(query["to"])),
        is_create=False,
        data=binary(query["data"]),
        value=U256(0),
    )
    tx = vm.TransactionEnvironment(
        origin=Address(binary(caller)),
        gas_limit=gas,
        effective_gas_price=Uint(0),
        execution_gas_grant=ExecutionGas(gas),
        state_gas_reservoir=StateGas(Uint(500_000 if probe else 0)),
        calldata_floor=Uint(0),
        access_list_addresses=set(),
        access_list_storage_keys=set(),
        accounts_with_paid_writes=set(),
        state=tx_state,
        blob_versioned_hashes=(),
        authorizations=(),
        index_in_block=None,
        tx_hash=None,
        top_level_context=context,
        frame_context=None,
    )
    revert_pc = None

    def trace(evm, event):
        nonlocal revert_pc
        if isinstance(event, OpStart) and event.op.name == "REVERT":
            revert_pc = int(evm.pc)

    if probe:
        previous = set_evm_trace(trace)
    try:
        result = process_top_level(block, tx)
    finally:
        if probe:
            set_evm_trace(previous)
    if probe:
        if tx_state.account_writes or tx_state.code_writes:
            raise ValueError("unsupported account or code write")
        return {
            "error": type(result.error).__name__ if result.error else None,
            "value": "0x" + result.return_data.hex(),
            "writes": {
                "0x" + addr.hex(): {"0x" + key.hex(): hex(int(v)) for key, v in changes.items()}
                for addr, changes in tx_state.storage_writes.items()
                if changes
            },
            "logs": [
                {
                    "address": "0x" + log.address.hex(),
                    "topics": ["0x" + t.hex() for t in log.topics],
                    "data": "0x" + log.data.hex(),
                }
                for log in result.logs
            ],
            "revertPc": revert_pc,
            "executionGas": int(gas) - int(result.gas_left),
        }
    if tx_state.account_writes or tx_state.storage_writes or tx_state.code_writes:
        raise ValueError("unexpected writes in view")
    return {
        "error": type(result.error).__name__ if result.error else None,
        "value": "0x" + result.return_data.hex(),
        "slots_read": sorted(
            ["0x" + addr.hex(), "0x" + key.hex()] for addr, key in tx_state.storage_reads
        ),
    }


def evaluate(data, probe):
    state = ProvenState(data["alloc"])
    results = []
    for query in data["queries"]:
        try:
            results.append(
                run(
                    state,
                    data["header"],
                    data["caller"],
                    query,
                    probe=probe,
                )
            )
        except MissingRead as exc:
            results.append({"error": str(exc), "value": None, "missing": exc.request})
        except (KeyError, ValueError) as exc:
            results.append({"error": str(exc), "value": None})
    return results


def main():
    if sys.argv[1:] == ["--stream"]:
        # Only the interpreter is shared. Every pass has a fresh ProvenState.
        for line in sys.stdin:
            data, probe = json.loads(line)
            print(json.dumps(evaluate(data, probe)), flush=True)
    else:
        json.dump(evaluate(json.load(sys.stdin), sys.argv[1:] == ["--probe"]), sys.stdout)


if __name__ == "__main__":
    main()
