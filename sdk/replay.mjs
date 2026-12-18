// R03: use the stock public SDK actions with only the RPC transport replaced.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { isDeepStrictEqual } from 'node:util'
import { pathToFileURL } from 'node:url'
import { BrowserProvider } from 'ethers'
import { createPublicClient, custom } from 'viem'

const read = path => readFileSync(new URL(path, import.meta.url))
const json = path => JSON.parse(read(path))
const dependencies = json('./package.json').dependencies
export const versions = Object.fromEntries(Object.entries(dependencies).map(([name, pin]) => {
  const { version } = json('./node_modules/' + name + '/package.json')
  if (version !== pin) throw new Error('Unexpected version for ' + name)
  return [name, version]
}))

const blockHash = '0xe804329ace03fbc00976dff7ce0e5d1142fe95dc8a770f322bfca0d0e70c6e68'
const inputs = ['erigon', 'geth', 'nimbus', 'original']

function* fixtures() {
  for (const source of inputs) {
    const prefix = source === 'original' ? '../fixtures/8510/' : '../fixtures/clients/' + source + '/'
    const manifest = json(prefix + 'manifest.json')
    function load(key) {
      const file = key + '.json'
      const bytes = read(prefix + file)
      if (createHash('sha256').update(bytes).digest('hex') !== manifest.files[file].sha256)
        throw new Error('Fixture checksum mismatch: ' + prefix + file)
      return JSON.parse(bytes).result
    }
    if (source !== 'original') {
      const block = load('block')
      const receipts = load('receipts')
      if (block.hash !== blockHash || block.transactions.length !== 34 || receipts.length !== 34)
        throw new Error('Unexpected block')
      for (const [index, tx] of block.transactions.entries())
        yield { source, route: 'block', index, tx, receipt: receipts[index] }
    }
    yield { source, route: 'single', index: 33, tx: load('transaction'), receipt: load('receipt') }
  }
}

function transport({ tx, receipt, index }) {
  for (const obj of [tx, receipt]) {
    if (obj.blockHash !== blockHash || Number(obj.transactionIndex) !== index || Number(obj.type) !== 6)
      throw new Error('Fixture identity mismatch')
  }
  if (tx.hash !== receipt.transactionHash || tx.frames.length !== receipt.frameReceipts.length)
    throw new Error('Transaction and receipt differ')
  return {
    async request({ method, params }) {
      if (method === 'eth_chainId') return tx.chainId
      if (params?.[0] !== tx.hash) throw new Error('Unrecorded transaction')
      if (method === 'eth_getTransactionByHash') return structuredClone(tx)
      if (method === 'eth_getTransactionReceipt') return structuredClone(receipt)
      throw new Error('Unexpected RPC method: ' + method)
    },
  }
}

function fieldState(parsed, raw, field) {
  if (!(field in raw)) return 'absent-in-source'
  if (parsed[field] === undefined) return 'dropped'
  return isDeepStrictEqual(parsed[field], raw[field]) ? 'unchanged' : 'transformed'
}

async function observe(action, raw, isReceipt) {
  let value
  try {
    value = await action()
  } catch (error) {
    // Never log the full transaction embedded in some SDK exceptions.
    return { error: error.code ?? error.name, reason: (error.shortMessage ?? error.message).slice(0,180) }
  }
  const fields = isReceipt ? ['frameReceipts', 'payer'] : ['frames','nonceKeys','maxFee']
  const result = {
    hashMatches: (value.hash ?? value.transactionHash) === (raw.hash ?? raw.transactionHash),
    type: value.type ?? null, typeHex: value.typeHex ?? null,
    fields: Object.fromEntries(fields.map(field => [field, fieldState(value, raw, field)])),
  }
  if (isReceipt) {
    result.status = value.status ?? null
    result.gasMatches = value.gasUsed === BigInt(raw.gasUsed)
    result.topLogs = value.logs?.length ?? null
    result.frameStatuses = value.frameReceipts?.map(frame => frame.status) ?? null
  }
  return result
}

export async function replay() {
  const cases = []
  for (const sample of fixtures()) {
    const { source, route, index, tx, receipt } = sample
    const rpc = transport(sample)
    const ethers = new BrowserProvider(rpc, undefined, { cacheTimeout: -1 })
    const viem = createPublicClient({ transport: custom(rpc, { retryCount: 0 }) })
    try {
      const row = {
        source, route, index, hash: tx.hash, status: receipt.status,
        frameStatuses: receipt.frameReceipts.map(f => f.status),
        topLogs: receipt.logs.length,
      }
      for (const [name, sdk, input] of [['ethers', ethers, tx.hash], ['viem', viem, { hash: tx.hash }]]) {
        row[name] = {
          transaction: await observe(() => sdk.getTransaction(input), tx, false),
          receipt: await observe(() => sdk.getTransactionReceipt(input), receipt, true),
        }
      }
      cases.push(row)
    } finally {
      ethers.destroy()
    }
  }
  return { versions, blockHash, cases }
}

function display({ versions, cases }) {
  console.log(versions)
  console.log('Source / route   SDK      N   Tx parsed   frames kept   Receipt parsed   frameReceipts kept')
  for (const source of inputs) {
    for (const route of ['block','single']) {
      const rows = cases.filter(c => c.source === source && c.route === route)
      if (!rows.length) continue
      for (const sdk of Object.keys(versions)) {
        const items = rows.map(row => row[sdk])
        const count = fn => String(items.filter(fn).length)
        console.log(
          (source + '/' + route).padEnd(16), sdk.padEnd(7), String(items.length).padStart(2),
          count(i => !i.transaction.error).padStart(10),
          count(i => i.transaction.fields?.frames === 'unchanged').padStart(13),
          count(i => !i.receipt.error).padStart(16),
          count(i => i.receipt.fields?.frameReceipts === 'unchanged').padStart(20),
        )
        const errors = new Set(items.filter(i => i.transaction.error).map(i => i.transaction.reason))
        for (const error of errors) console.log('   ', error)
      }
    }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const result = await replay()
  if (process.argv.includes('--json')) console.log(JSON.stringify(result, null, 2))
  else display(result)
}
