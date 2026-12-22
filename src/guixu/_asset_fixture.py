"""Synthetic one-token ERC-721 subset and two forwarding spenders. Local EELS only."""

import json

from execution_testing import Bytes, Conditional
from execution_testing import Op as O


def check(condition):
    return Conditional(condition=condition, if_true=O.JUMPDEST, if_false=O.REVERT(0, 0))


def forward(target):
    return (
        O.CALLDATACOPY(0, 0, O.CALLDATASIZE)
        + check(O.CALL(O.GAS, target, 0, 0, O.CALLDATASIZE, 0, 0))
        + O.STOP
    )


def nft():
    # Token ID 1, slots 0 owner, 1 approval, 2/3 balances for the fixed pair.
    selector = O.SHR(224, O.CALLDATALOAD(0))
    owner = O.SLOAD(0)
    to = O.CALLDATALOAD(36)
    transfer = (
        check(O.EQ(selector, 0x23B872DD))
        + check(O.EQ(O.CALLDATALOAD(68), 1))
        + check(O.EQ(owner, O.CALLDATALOAD(4)))
        + check(O.EQ(to, 0xBEEFCAFE))
        + check(O.OR(O.EQ(O.CALLER, owner), O.EQ(O.CALLER, O.SLOAD(1))))
        + check(O.EQ(O.SLOAD(2), 1))
        + O.SSTORE(1, 0)
        + O.SSTORE(0, to)
        + O.SSTORE(2, 0)
        + O.SSTORE(3, 1)
        + O.STOP
    )
    revoke = (
        check(O.EQ(O.CALLER, owner))
        + check(O.EQ(to, 1))
        + check(O.ISZERO(O.CALLDATALOAD(4)))
        + O.SSTORE(1, 0)
        + O.STOP
    )
    return Conditional(condition=O.EQ(selector, 0x095EA7B3), if_true=revoke, if_false=transfer)


if __name__ == "__main__":
    print(
        json.dumps(
            [
                str(Bytes(x))
                for x in [
                    nft(),
                    forward(0xC02AAA39B223FE8D0A0E5C4F27EAD9083C756CC2),
                    forward(0x72101),
                ]
            ]
        )
    )
