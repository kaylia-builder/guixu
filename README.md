# GUIXU · 归墟

**[Try the public examples · 体验 8 个公开案例](https://kaylia-builder.github.io/guixu/beta/)**

The hosted example viewer uses precomputed EELS results from public historical proofs.
Compare a snapshot with its conditional rehearsal, share a case link, or download HTML
and JSON. No personal wallet input, wallet connection or transaction is needed.
For a fresh rehearsal of a public address, run the local app below.

## Local web rehearsal

**[中文上手与验收指南](P1.zh.md)** · [Open the local app](http://127.0.0.1:8765/) · [P1.7 邀请版预览与自检](P1.7.zh.md)

After [setup](RESTORE.zh.md#新环境安装), run `.venv/bin/python -m guixu.web --open`
from the repository root. On a configured Mac you can also use the
[Finder launcher](MIGRATION.zh.md#网页版测试账户预演). The service only listens on loopback.

* Enter a **public Ethereum mainnet address** in **迁移预演**, confirm the
  read-only request and the old-key authorization assumption, then click
  **开始预演**. The selected RPC provider sees the address and network origin.
  The default path verifies one account at a finalized block. It skips asset
  discovery, token approvals, NFTs and DeFi positions.
* For a plain account with no code and empty storage, GUIXU imports the
  original balance and nonce into EELS Bogota on isolated chain 31337.
  It tests the switch, rollback and two independent ETH transfers. A funding
  shortfall can trigger a separate control with test ETH. The report retains
  both results. Contract, delegated and unsupported accounts get an explanation.
  A green result requires a successful switch, rollback check and 0.00001 ETH
  transfer with the original balance. The 0.01 ETH transfer may settle on a
  separate funded copy only if the original fell short of the principal or
  had too little left after reserving gas. Check the summary for which
  transfers settled with the original balance.
* **用公开样本预演** replays the account proof at block 26,679,832 offline.
  A failed live request never falls back to the example. Look for the green
  conditional verdict, the original 0.01 ETH shortfall and the funded settlement.
* Refresh the same tab to resume. The latest completed migration report and
  proof are available for five minutes. HTML and JSON use a shortened address
  and omit balances. **下载完整证据 JSON** under **技术依据** separately exports
  the full public address, balance, proof and execution records.
* **资产与授权检测** and **历史资产案例** in the footer open the separate asset
  workflow. Its snapshots expire after ten minutes and its exports include
  balances. **测试账户** runs a separate temporary wallet experiment with a
  30-minute history. **清除本页数据** clears this tab's completed work.
  Existing downloads stay on your device.

The macOS launcher uses port 8766 when an older GUIXU service occupies 8765.
Run `scripts/start_web.sh --no-open` to print the selected loopback URL on that Mac.

No real wallet key or signature is required. Nothing is broadcast. Results depend
on a single provider's block header, the proven state subset and an experimental
wallet. Simulated calls as an approved operator do not prove control or access
through Permit2 or a marketplace.

### Invited beta candidate

After the same local setup, run `.venv/bin/python -m guixu.web --preview` and
open [the loopback preview](http://127.0.0.1:8788/). Enter your own public
address and confirm the selected RPC provider for this read. The sandbox
runs locally without an identity provider. Never expose either loopback UI to the Internet.

For the separate Access-protected origin, install `uv sync --locked --extra beta`
and run `.venv/bin/python -m guixu.readiness` from the checkout root. The default
check runs the migration example, seven asset archives and a test account offline
and reports `walletFlow: NOT_RUN`. Add `--rpc drpc` for a read-only mainnet
rehearsal of a public address outside the archives. A local pass leaves
public deployment, real-device acceptance and P1.6 reliability validation open.
See [the operator guide](P1.7.zh.md) for the trust boundary, limits and rollback.

**[第二阶段 · 本地抗量子迁移实验](MIGRATION.zh.md)** · `guixu migrate-local --help`

Create a temporary test account, deploy the EELS test wallet, switch its
authorization to leanSPHINCS and verify transfers and rollback in Bogota.
The experiment accepts no wallet, signing key or RPC endpoint.
After [setup](RESTORE.zh.md#新环境安装), run `.venv/bin/guixu migrate-local`
or double-click `归墟测试预演.command` on macOS. Each run writes a new
offline Chinese HTML report and its JSON evidence under `.guixu/reports/`.

**[指定主网快照的条件预演](MIGRATION.zh.md#指定快照的条件预演)** · `guixu rehearse-snapshot --help`

A separate local experiment requires the private block 26667367 bundle.
Old-key authorization is assumed. It checks two independent native transfers
and replays listed read-only calls after migration. Nothing is broadcast.

**[主网单账户还原与实测结果](RESTORE.zh.md)** · `guixu restore --help`

Restore one public mainnet account into an isolated Hegotá state test. Verify
the account proof, balance, nonce, code and selected slots at one block.
No signing or transaction execution. This does not simulate a wallet migration.

**[合约状态离线复查](RESTORE.zh.md#合约状态离线复查)** · `guixu portfolio --help`

Replay a saved list of contract calls in Bogota using proven accounts, code
and storage. Missing data fails the check. The command does not discover assets.

**[主网分叉与 L2 对照](RESTORE.zh.md#主网分叉与-l2-对照)** · `guixu fork --help`

Compare RPC and Anvil reads on Ethereum, Arbitrum One, Base or OP Mainnet.
On Ethereum, Bogota fetches missing accounts and slots from the fork, then
replays the queries offline after proof verification.

## Original archive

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

## R02 · Compare clients

Run `uv run --no-sync guixu clients` or append `--json`. The default input is
[fixtures/clients](fixtures/clients). Each client returned the same 34 transaction
hashes, typed receipts, gas totals, block log bloom and reported state root for
block 8,510. All three indicate batch rollbacks at indices 5, 18 and 32.
The state root is compared as reported. GUIXU does not rerun the block.

| Client | Build | Single #33 status | Top-level logs |
| --- | --- | --- | --- |
| Erigon | 3.10.0-dev-a1099094 | 1 | 1 |
| Geth | v1.17.12-unstable-189a6185-20261217 | 1 | 1 |
| Nimbus | v0.4.5-26a0bc8a | 1 | 1 |

The public eRPC gateway routed each capture to a specific upstream on
2026-12-18 UTC. The capture checks the returned upstream hostname and cache
MISS on every request and brackets the reads with matching client versions.
These identifiers come from one gateway. The original mixed-route sample
remains unattributed. None of the three routed captures reproduced its single
receipt's status 0 and empty top-level logs. Geth omitted empty nonceKeys and
empty frame targets. Decoding those defaults yields matching hashes and roots.

To repeat while these routes are live, use a fresh parent directory and run
`python scripts/capture.py <parent>/geth --client geth` for each of `geth`,
`erigon` and `nimbus`, substituting the same name twice. Then run
`guixu clients --archive <parent>`. Existing directories are never overwritten.

## R03 · Replay SDK calls

With Node.js 22+ and npm, run from the checkout root.

```sh
npm --prefix sdk ci --ignore-scripts --no-audit --no-fund
npm --prefix sdk test
node sdk/replay.mjs
node sdk/replay.mjs --json
```

The [offline harness](sdk/replay.mjs) uses ethers BrowserProvider and viem
createPublicClient with an in-memory EIP-1193 transport. It feeds each SDK
34 block-extracted transaction/receipt pairs per client through the single-item
getTransaction and getTransactionReceipt actions. Four additional single-item
responses for #33 cover the three backends and the original archive.
That gives 106 pairs per SDK across 34 distinct transactions.

| SDK | Transaction parsing | Receipt parsing |
| --- | --- | --- |
| ethers 6.17.0 | 0/106. Missing r on Erigon and Geth, invalid gasLimit on Nimbus and the original input | 106/106. Omits frameReceipts and payer |
| viem 2.58.14 | 106/106. Preserves frames and typeHex 0x6, leaves the named type undefined | 106/106. Preserves frameReceipts and payer |

The regression tests expect these observed limitations. A green test run
does not certify full type-6 support. Both SDKs follow the supplied top-level
status, including the older #33 response. Inspect frame statuses and rollback
scope before interpreting business effects. Signing and broadcasting are outside
this replay.
