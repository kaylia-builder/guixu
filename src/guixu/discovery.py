"""Bounded mainnet discovery. Events and screening calls are hints, never state proofs."""

from . import fork, mainnet
from .fork_plan import USDC, WETH
from .mainnet import word
from .protocol import digest, qty, raw

ZERO = "0x" + "00" * 20
TOKENS = {
    WETH[1]: "WETH",
    USDC[1]: "USDC",
    "0xdac17f958d2ee523a2206206994597c13d831ec7": "USDT",
    "0x6b175474e89094c44da98b954eedeac495271d0f": "DAI",
    "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599": "WBTC",
    "0x514910771af9ca656af840dff83e8264ecf986ca": "LINK",
    "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984": "UNI",
    "0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0": "wstETH",
}
COLLECTIONS = {
    "0xbc4ca0eda7647a8ab7c2061c2e118a18a936f13d": "BAYC",
    "0x60e4d786628fea6478f785a6d7e704777c86a7c6": "MAYC",
    "0xc36442b4a4522e871399cd717abdd847ab11fe88": "Uniswap V3",
    "0x57f1887a8bf19b14fc0df6fd9b2acc9af147ea85": "ENS",
    "0xbd3531da5cf5857e7cfaa92426877b022e612cf8": "Pudgy Penguins",
}
EDITIONS = {
    "0x495f947276749ce646f68ac8c248420045cb7b5e": "Shared Storefront",
    "0xd4416b13d2b3a9abae7acd5d6c2bbdbe25686401": "ENS NameWrapper",
    "0x76be3b62873462d2142405439777e971754e8e77": "Parallel",
}
KNOWN = TOKENS | COLLECTIONS | EDITIONS
SEAPORT = "0x1e0049783f008a0085193e00003d00cd54003c71"


def event(signature):
    return "0x" + digest(signature.encode()).hex()


TRANSFER = event("Transfer(address,address,uint256)")
APPROVAL = event("Approval(address,address,uint256)")
ALL = event("ApprovalForAll(address,address,bool)")
SINGLE = event("TransferSingle(address,address,address,uint256,uint256)")
BATCH = event("TransferBatch(address,address,address,uint256[],uint256[])")


def address(value):
    b = raw(value, 32)
    if any(b[:12]):
        raise ValueError("incorrect ABI address padding")
    return "0x" + b[12:].hex()


def batch_ids(data):
    """Canonical encoding of two equally sized arrays. Bound before iterating."""
    if len(data) < 128 or len(data) % 32:
        raise ValueError("truncated batch")

    def at(i):
        return int.from_bytes(data[32 * i : 32 * (i + 1)], "big")

    n = at(2)
    if not (
        at(0) == 64
        and 0 < n <= 128
        and at(1) == 96 + 32 * n
        and len(data) == (4 + 2 * n) * 32
        and at(3 + n) == n
    ):
        raise ValueError("invalid or oversized batch")
    return [str(at(i)) for i in range(3, 3 + n)]


def parse(rows, owner, first, last):
    tokens = {}
    operators = {}
    dropped = 0
    for row in rows:
        try:
            if row.get("removed") is not False or not first <= qty(row["blockNumber"]) <= last:
                continue
            token = "0x" + raw(row["address"], 20).hex()
            topics = row["topics"]
            if (
                token in (ZERO, owner)
                or not isinstance(topics, list)
                or not 3 <= len(topics) <= 4
            ):
                raise ValueError
            signature = topics[0]
            if len(row["data"]) > 2 + (4 + 2 * 128) * 64:
                raise ValueError
            data = raw(row["data"])
            if signature in (TRANSFER, APPROVAL, ALL):
                a, b = map(address, topics[1:3])
                if a != owner and not (signature == TRANSFER and b == owner):
                    continue
                if len(topics) == 4 and not data and signature != ALL:
                    # ERC-721 token-specific permission always comes from getApproved.
                    token_id = str(int.from_bytes(raw(topics[3], 32), "big"))
                    tokens["ERC-721", token, token_id] = None
                elif len(topics) == 3 and len(data) == 32:
                    if signature == ALL and int.from_bytes(data, "big") not in (0, 1):
                        raise ValueError
                    if signature != ALL:
                        tokens["ERC-20", token, None] = None
                    if signature in (APPROVAL, ALL) and b not in (owner, ZERO):
                        ops = operators.setdefault(token, [])
                        if b not in ops:
                            ops.append(b)
                else:
                    raise ValueError
            elif signature in (SINGLE, BATCH) and len(topics) == 4:
                _, a, b = map(address, topics[1:])
                if owner not in (a, b):
                    continue
                if signature == SINGLE:
                    if len(data) != 64:
                        raise ValueError
                    ids = [str(int.from_bytes(data[:32], "big"))]
                else:
                    ids = batch_ids(data)
                for n in ids:
                    tokens["ERC-1155", token, n] = None
            else:
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            dropped += 1
    return {"tokens": list(tokens), "operators": operators, "dropped": dropped}


def events(url, owner, height):
    """Use only the user's selected node. Ranges end at or before the pinned header."""
    scoped = url == "https://ethereum-rpc.publicnode.com"
    span, count = (8192, 1) if scoped else (100, 3)
    first = max(0, height - span * count + 1)
    account = word(owner)
    filters = [
        [TRANSFER, None, account],
        [[TRANSFER, APPROVAL, ALL], account],
        [[SINGLE, BATCH], None, None, account],
        [[SINGLE, BATCH], None, account],
    ]
    requests = []
    for end in range(height, first - 1, -span):
        for topics in filters:
            query = {
                "topics": topics,
                "fromBlock": hex(max(0, end - span + 1)),
                "toBlock": hex(end),
            }
            if scoped:
                query["address"] = list(KNOWN)
            requests.append(query)

    def fetch(q):
        try:
            rows = mainnet.rpc(url, "eth_getLogs", q)
            if isinstance(rows, list):
                return rows[-256:], max(0, len(rows) - 256), None
        except mainnet.RPCFailure as exc:
            return [], 0, str(exc)
        return [], 0, "事件返回格式异常"

    results = fork.parallel(fetch, requests)
    errors = [err for _, _, err in results if err]
    found = parse([r for rows, _, _ in results for r in reversed(rows)], owner, first, height)
    found["dropped"] += sum(n for _, n, _ in results)
    return dict(
        found,
        firstBlock=first,
        lastBlock=height,
        contracts=list(KNOWN) if scoped else [],
        errors=list(dict.fromkeys(errors)),
        failedQueries=len(errors),
        queries=len(requests),
        status="UNAVAILABLE"
        if len(errors) == len(requests)
        else "PARTIAL"
        if errors or found["dropped"]
        else "SCANNED",
    )
