# GUIXU · 归墟

Offline analysis of 34 real frame transactions in **hegota-devnet-0 block 8,510**.
The archive contains 15 leanSPHINCS and 19 secp256k1 transactions. The first
exercise is to explain why a proof frame billed at 21,300 gas appeared in
a transaction billed at **385,184 gas**.

[中文复现指南](REPLAY.zh.md) · [RPC manifest](fixtures/8510/manifest.json) · [Pinned EIP-8141](https://github.com/ethereum/EIPs/blob/2a8d5a46/EIPS/eip-8141.md)

## Reproduce from the repository root

Use Python 3.12 and uv. Only setup needs the package registry.

```sh
uv sync --locked
uv run --no-sync guixu inspect
uv run --no-sync guixu inspect --index 5 --json
uv run --no-sync guixu verify
uv run --no-sync pytest -q
```

The CLI checks the archived block before showing a transaction. Indices are
zero-based. Index 33 is the default. Index 5 includes a failed atomic batch
with frame statuses 1, 0, 2. Add `--json` to either command to export
machine-readable output. Exit 0 means all requested checks passed, 1 means
a mismatch or invalid archive, and 2 means an inconclusive calculation or CLI usage error.

## Compare RPC receipts offline

```sh
uv run --no-sync guixu compare
uv run --no-sync guixu compare --index 33 --against fixtures/8510/receipt.json --json
```

The first command compares the archived block and single receipt for index 33.
For any index in this block, pass a receipt object or a single JSON-RPC response
with `--against`. The block and transaction identities must match. Exit 0 means
the typed receipt bytes match, even if RPC fields differ. Exit 1 indicates a
payload mismatch or invalid input. Missing optional RPC fields display as unknown.

In this capture the single response exposes no top-level logs and a zero bloom,
while the block response exposes one log. Both carry the same log inside frame 2.
GUIXU compares ordered log payloads, ignoring provider indexing metadata, and
rebuilds the block bloom from frame logs. See the [receipt and log rules](https://github.com/ethereum/EIPs/blob/2a8d5a46/EIPS/eip-8141.md#receipt-encoding).

## What is checked

1. [Archive](src/guixu/archive.py) checks the raw response SHA-256 digests,
   chain ID, genesis hash, block identity, transaction indices, and cumulative gas.
2. [Protocol](src/guixu/protocol.py) reconstructs the typed RLP payload and
   the two-part transaction identifier. The signature hash commits to claims
   and proof lengths. The witness hash commits to the ordered proof digests.
   The transaction trie stores the full typed payload.
3. Both ordered Merkle Patricia tries are rebuilt with RLP-encoded indices.
   Their roots must match the archived block and pinned reference roots.
   For index 33, single and block RPC responses must give the same transaction
   and consensus receipt. The RPC-only top-level statuses differ in this capture.
4. [Gas](src/guixu/gas.py) derives intrinsic charges, per-frame RLP sizes and
   the data floor. It uses the per-frame execution and state meters from
   the receipts, holding out the transaction total until comparison.

### Research 001 · index 33

| Quantity | Value |
|---|---:|
| Proof input (claim + public key + signature) | 64 + 36 + 5,646 bytes |
| Encoded PROOF, VERIFY, SENDER | 5,781 + 11 + 39 bytes |
| Intrinsic charge | 110,977 gas |
| Frame execution | 21,300 + 5,293 + 3,000 gas |
| State gas | 0 |
| Standard total before refunds | 140,570 gas |
| Data floor | 12,000 + 64 × 5,831 = 385,184 gas |
| Observed total | 385,184 gas |

For 31 transactions the floor fixes the result for every permissible refund.
For indices 8, 11 and 21, the isolated native proof is followed by a warm
sender verification and a cold value transfer. Both spend only their entry
charges (100 and 3,000 gas). No gas remains to execute a refund-producing storage
write. The implementation uses this narrow condition to establish zero refund.
Otherwise missing refund evidence yields a range and an inconclusive verdict
when the range has more than one possible total.

## Provenance and limits

The [archive](fixtures/8510/) preserves public JSON-RPC response bodies captured
on 2026-12-18 UTC. The gateway can cache or route calls to different backends.
The observed client version cannot identify the producer of each response.
The manifest protects against accidental changes. The block hash and roots are
local reference values from that capture. Canonicality requires a trusted external
header. This is receipt-assisted accounting for one historical profile. It does
not execute the EVM, verify cryptographic signatures, establish finality, or
infer business success from a receipt.

To repeat the read-only capture while the endpoint is available, use a fresh
directory and curl. The existing archive is never overwritten.

```sh
uv run --no-sync python scripts/capture.py /tmp/guixu-8510-fresh
uv run --no-sync guixu verify --archive /tmp/guixu-8510-fresh
```

The CLI expects the fixtures from this checkout. A standalone wheel contains
only the Python package. Supply `--archive` when running outside the repository.

[Execution test release](https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v0.1.0) · [Account access pricing](https://eips.ethereum.org/EIPS/eip-8038) · [MIT license for GUIXU code](LICENSE)
