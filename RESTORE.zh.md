# GUIXU 第一阶段 · 主网单账户还原

**已实测 3 个公开样例。** 在主网区块 [26,667,143](https://etherscan.io/block/26667143) 读取账户，核对证明，再从本地 Hegotá 执行器读回。未签名、未发交易、未做迁移。

| 公开样本与原始证明 | 主网余额 = 本地余额（wei） | Nonce | 代码长度 | 还原范围 |
|---|---:|---:|---:|---|
| [普通账户 0x28c6…1d60](fixtures/mainnet/26667143/wallet.json) | 818302370443491800 | 18915339 | 0 字节 | 本账户存储根一致 |
| [委托账户 0xd8da…6045](fixtures/mainnet/26667143/account.json) | 5974587296220555566 | 5979 | 23 字节 | 本账户存储根一致，委托目标未载入 |
| [WETH 合约 0xc02a…6cc2](fixtures/mainnet/26667143/contract.json) | 2150271582635621853794496 | 1 | 3124 字节 | 仅核对槽 0、1、2、999，最后一个为零 |

## 本机离线复现

在 GUIXU 仓库根目录执行。已配置好本地环境时只需运行这一条命令。输出目录须为新目录。

```sh
.venv/bin/guixu restore --snapshot fixtures/mainnet/26667143/wallet.json \
  --expect-hash 0x0c2b68792b431d3b072b344aca8f0b37577d9213cb42883eaab1f1ce2532d7ab \
  --out .guixu/demo
```

换成 `account.json` 或 `contract.json` 即可检查其他样本。快照由 PublicNode 读取，区块哈希和状态根另用 dRPC 对照。上面的 `--expect-hash` 固定这次交叉核对的区块。程序不自行验证共识层最终性。

## 读取其他公开地址

```sh
.venv/bin/guixu restore 0x28c6c06298d514db089934071355e5743bf21d60 \
  --rpc https://ethereum-rpc.publicnode.com --out .guixu/live
```

- 可替换为自己的公开地址。节点能看到查询的地址、存储槽和网络来源。没有签名步骤，请勿输入私钥或助记词。带密钥的 RPC 地址建议通过 `GUIXU_RPC_URL` 提供，省略 `--rpc`。
- 默认取节点返回的 `finalized` 区块。可用 `--block 26667143` 指定高度，用 `--slot 0 --slot 1` 选取存储槽。旧区块可能需要保留历史状态的节点。
- 所有读取固定到同一区块哈希。节点需支持 [EIP-1898](https://eips.ethereum.org/EIPS/eip-1898) 和 [EIP-1186](https://eips.ethereum.org/EIPS/eip-1186)。当前只支持主网 Prague 起与样例相同的区块头格式。缺失证明或账户不存在时停止。未提供 `--expect-hash` 时，区块来源仍需信任 RPC 或快照提供者。

## 如何读结果

先看输出目录中的 `report.json`。另有 `snapshot.json`（链上字段与证明）、`alloc.json`（已验证输入）、`sandbox.json`（执行器返回值）。

- **MATCH** 表示单账户余额、Nonce、代码和本账户存储根吻合。**PARTIAL_MATCH** 表示指定字段一致，但本地存储根与链上不同，不能当作完整合约。两种情况均返回 0，自动化流程需读 `--json` 中的 `storage_complete`。实际校验失败返回 1，参数有误返回 2。
- 主网状态根用于验证账户证明。GUIXU 另用单账户和已选槽计算本地状态根，与 EELS 返回值核对。两套根覆盖的数据不同。
- 只导入一个地址。代币余额、授权、DeFi 仓位通常在其他合约中，未自动还原。委托账户请检查 `delegate_not_loaded`。即使 MATCH 也不能推断迁移后可正常使用。

## 合约状态离线复查

有多合约快照时，执行 `guixu portfolio`。命令只读取本地文件，逐项比对主网查询记录和本地 EELS 返回的原始字节。请使用独立核对过的区块哈希，输出到新目录。

```sh
.venv/bin/guixu portfolio "$BUNDLE" --expect-hash "$BLOCK_HASH" --out .guixu/replay
```

快照目录需要以下文件，单账户的 `restore` 输出不足以复查合约。

- `wallet.json` 和 `contracts/<小写地址>.json` 使用与 `restore` 的 `snapshot.json` 相同的格式。所有账户、代码和选定存储槽都要通过同一区块的证明校验，包括值为零的槽。
- `plan.json` 是查询数组，每项包含 `label`、`to`、`data`。调用者为钱包地址，ETH 金额为零，执行预算为 200 万 gas。
- `views/0.json`、`views/1.json` 等按计划顺序保存主网查询。每项包括上述三个字段和 `caller`、`blockHash`、`value`（十六进制返回数据）、`expected_revert`（布尔值）。查询记录来自 RPC，证明只验证执行所用状态。建议自行核对查询中的合约和参数。

程序把验证后的状态写入 `alloc.json`。每项查询使用独立的本地执行环境，缺失证明、读取未载入的数据、出现写入或结果不同都会导致失败。详见 `report.json`。

| 退出码 | 含义 |
|---|---|
| 0 | 清单内的调用均成功，且非空返回值一致 |
| 1 | 校验失败、执行失败或结果不一致 |
| 2 | 参数有误 |
| 3 | 其余结果一致，部分调用回退、返回空数据或余额返回长度异常，相关数值未知 |

## 非标准余额查询识别

`guixu portfolio` 和 `guixu fork` 会自动检查清单中参数编码正确的 `balanceOf(address)` 调用。查看每条结果的 `balance_check`。执行结果不一致时优先报告 `MISMATCH`，不推断余额。

| reason | 含义 |
|---|---|
| `UINT256_RETURNED` | 收到 32 字节，`balance_raw` 是未换算精度的十进制字符串，包含真实返回的零 |
| `NONSTANDARD_NO_BALANCE_OF` | 调用一致回退，合约的入口代码表明该方法直接进入默认回退路径 |
| `CALL_REVERTED` | 调用回退，无法断言缺少接口 |
| `EMPTY_RETURN` | 返回空数据 |
| `NONSTANDARD_RETURN_LENGTH` | 非空返回值长度不为 32 字节，状态为 `UNVERIFIED_FORMAT` |

只有第一种情况会写入数值，其他情况均为 `null`。识别缺少入口仅覆盖部分 Solidity 编译器生成的分派代码。遇到未知代码或代理转发，单凭查询回退或找不到选择器不能认定接口缺失。主网使用已验证的字节码，L2 在空回退时对照节点与分叉的合约代码。

[ERC-20](https://eips.ethereum.org/EIPS/eip-20) 和 [ERC-721](https://eips.ethereum.org/EIPS/eip-721) 都定义了这个方法。这里只检验余额查询兼容性，无法据此认定代币种类、完整标准合规性或资产真伪。

命令不自动发现资产，也不验证所有协议、历史授权、其他网络或迁移能否成功。当前执行环境用于普通合约读取，不提供历史区块哈希，也不模拟完整交易费用。

## 主网分叉与 L2 对照

需要本机有 Anvil（实测 1.8.1）和下文安装的 EELS。每条链分别指定公开 RPC、已确认区块高度和由另一来源核对的哈希。地址和查询会发送至相应节点。`--rpc` 会传给 Anvil 进程，勿在命令行提供含密钥的网址。

```sh
.venv/bin/guixu fork "$ADDRESS" --chain-id 1 --rpc "$PUBLIC_RPC" \
  --block "$HEIGHT" --expect-hash "$BLOCK_HASH" --out .guixu/fork-mainnet
```

- 主网可用 `--proof-rpc` 单独指定支持区块哈希及历史证明的节点。默认从同一节点获取证明。工具检查本地分叉的链 ID、区块哈希和状态根，只在回环地址临时启动 Anvil，关闭挖矿和预充值账户，结束时停止分叉。
- 主网 Hegotá 实验执行器从钱包开始，遇到缺失的账户或存储槽时按需读取分叉。每轮重新执行，最多 32 轮。工具用区块状态根验证读到的账户、合约代码与存储，最后通过 `portfolio` 离线重跑。账户不存在、节点缺历史证明或不能复现时会明确失败。当前需要证明中存在的账户。
- L2 可选 `--chain-id 42161`、`8453`、`10`，每条链需更换对应节点、区块和输出目录。用标准 EVM 模式读取合约。Arbitrum 缺少 blob gas 字段时使用 Shanghai 兼容模式。该模式不执行 EIP-7702 委托逻辑。L2 仅比较节点与分叉读数，不校验 L2 的状态证明、原生费用、排序器、桥消息或跨链最终性。
- 默认清单覆盖 USDC、WETH、二者对 Permit2 的额度、Aave V3 账户配置和 Uniswap V3 仓位 NFT 数量。Arbitrum 另查 USDC.e。合约来源见 [Circle](https://developers.circle.com/stablecoins/usdc-contract-addresses)、[Aave 地址簿](https://github.com/bgd-labs/aave-address-book/tree/main/src) 和 [Uniswap V3](https://docs.uniswap.org/contracts/v3/reference/deployments)。可用 `--plan` **替换**默认清单，格式见上节。请检查查询中的地址参数是否对应目标钱包和网络。
- 读取 `fork.json` 查看账户和各次调用。若有 [EIP-7702 委托标记](https://eips.ethereum.org/EIPS/eip-7702)，会另对照目标合约字节码。仅核对代码，未验证控制权。退出码沿用上表。主网可用输出的 `bundle/` 离线复查。L2 报告记录查询结果，不含可离线执行的完整快照。

清单一致只适用于当次列出的读取。工具不会自动列出所有资产、授权对象或仓位，也不会发送交易或验证迁移。

## 新环境安装

需要 Git、Python 3.12、uv 0.13.4 或更高版本。执行器使用独立虚拟环境，固定在 [Hegotá Devnet-0 v0.1.0](https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v0.1.0) 的提交 `58942c65b3`。已安装可用版本时可用 `--evm` 指定可信的可执行文件。

```sh
uv sync --locked
scripts/setup_eels.sh
.venv/bin/python -m pytest -q tests/test_restore.py
```

未安装执行器时，3 个执行器集成测试会跳过。使用 `t8n --state.fork Bogota --state-test` 导入空交易列表，禁用区块系统调用。环境字段仅用于初始化，不能用这次结果证明交易执行等价。
