"""Small, explicit read set for fork comparisons. No asset discovery implied."""

from .protocol import digest, raw

USDT = "0xdac17f958d2ee523a2206206994597c13d831ec7"
USDC = {
    1: "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
    10: "0x0b2c639c533813f4aa9d7837caf62653d097ff85",
    8453: "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
    42161: "0xaf88d065e77c8cc2239327c5edb3a432268e5831",
}
WETH = {
    1: "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
    10: "0x4200000000000000000000000000000000000006",
    8453: "0x4200000000000000000000000000000000000006",
    42161: "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
}
AAVE_POOL = {
    1: "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2",
    10: "0x794a61358d6845594f94dc1db02a252b5b4814ad",
    8453: "0xa238dd80c259a72e81d7e4664a9801593f98d1c5",
    42161: "0x794a61358d6845594f94dc1db02a252b5b4814ad",
}
PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3"


def default_plan(chain, address):
    if chain not in USDC:
        raise ValueError("no built-in plan for this network")
    manager = (
        "0x03a520b32c04bf3beef7beb72e919cf822ed34f1"
        if chain == 8453
        else "0xc36442b4a4522e871399cd717abdd847ab11fe88"
    )
    plan = []

    def add(label, target, signature, *args):
        data = digest(signature.encode())[:4] + b"".join(
            raw(a, 20).rjust(32, b"\0") for a in args
        )
        plan.append({"label": label, "to": target, "data": "0x" + data.hex()})

    add("Aave V3 configuration", AAVE_POOL[chain], "getUserConfiguration(address)", address)
    add("Uniswap V3", manager, "balanceOf(address)", address)
    for symbol, contract in (("USDC", USDC[chain]), ("WETH", WETH[chain])):
        add(symbol + " decimals", contract, "decimals()")
        add(symbol, contract, "balanceOf(address)", address)
        add(symbol + " Permit2", contract, "allowance(address,address)", address, PERMIT2)
    if chain == 42161:
        add(
            "USDC.e",
            "0xff970a61a04b1ca14834a43f5de4533ebddb5cc8",
            "balanceOf(address)",
            address,
        )
    return plan
