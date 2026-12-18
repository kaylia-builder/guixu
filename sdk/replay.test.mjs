import assert from 'node:assert/strict'
import test from 'node:test'
import { replay } from './replay.mjs'

const { cases, versions } = await replay()

test('exact package versions and 34 block records plus a single response per client', () => {
  assert.deepEqual(versions, { ethers: '6.17.0', viem: '2.58.14' })
  assert.equal(cases.length, 106)
  for (const source of ['erigon', 'geth', 'nimbus']) {
    const rows = cases.filter(c => c.source === source)
    const block = rows.filter(c => c.route === 'block')
    assert.equal(block.length, 34)
    assert.equal(new Set(block.map(c => c.hash)).size, 34)
    assert.equal(rows.find(c => c.route === 'single').hash, block[33].hash)
  }
})

test('ethers rejects frame transactions with client-specific parse errors', () => {
  for (const row of cases) {
    const result = row.ethers.transaction
    if (['erigon', 'geth'].includes(row.source)) {
      assert.equal(result.error, 'INVALID_ARGUMENT')
      assert.match(result.reason, /missing r/)
    } else {
      assert.equal(result.error, 'BAD_DATA')
      assert.match(result.reason, /gasLimit/)
    }
  }
})

test('ethers returns total gas and status but omits the frame receipts and payer', () => {
  for (const row of cases) {
    const result = row.ethers.receipt
    assert.ok(result.hashMatches && result.gasMatches)
    assert.equal(result.type, 6)
    assert.equal(result.status, Number(row.status))
    assert.equal(result.topLogs, row.topLogs)
    assert.deepEqual(result.fields, { frameReceipts: 'dropped', payer: 'dropped' })
  }
})

test('viem preserves raw arrays and typeHex without a named transaction type', () => {
  for (const row of cases) {
    const { transaction, receipt } = row.viem
    assert.ok(transaction.hashMatches && receipt.hashMatches && receipt.gasMatches)
    assert.equal(transaction.type, null)
    assert.equal(transaction.typeHex, '0x6')
    assert.equal(transaction.fields.frames, 'unchanged')
    assert.equal(transaction.fields.nonceKeys, row.source === 'geth' ? 'absent-in-source' : 'unchanged')
    assert.equal(receipt.type, '0x6')
    assert.equal(receipt.topLogs, row.topLogs)
    assert.deepEqual(receipt.fields, { frameReceipts: 'unchanged', payer: 'unchanged' })
    assert.deepEqual(receipt.frameStatuses, row.frameStatuses)
    assert.equal(receipt.status, Number(row.status) ? 'success' : 'reverted')
  }
})

test('three atomic rollbacks per backend preserve skipped-frame evidence only in viem', () => {
  const rolledBack = cases.filter(c => c.frameStatuses.includes('0x2'))
  assert.equal(rolledBack.length, 9)
  for (const row of rolledBack) {
    assert.ok([5, 18, 32].includes(row.index))
    assert.deepEqual(row.viem.receipt.frameStatuses.slice(-3), ['0x1', '0x0', '0x2'])
    assert.equal(row.ethers.receipt.frameStatuses, null)
  }
})

test('same transaction and frame statuses, different SDK summaries from archived top-level status', () => {
  const singles = cases.filter(c => c.route === 'single')
  assert.equal(singles.length, 4)
  assert.equal(new Set(singles.map(c => c.hash)).size, 1)
  for (const row of singles) {
    assert.deepEqual(row.frameStatuses, ['0x1', '0x1', '0x1'])
    const original = row.source === 'original'
    assert.equal(row.ethers.receipt.status, original ? 0 : 1)
    assert.equal(row.viem.receipt.status, original ? 'reverted' : 'success')
  }
})
