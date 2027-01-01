import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { allocateEqual, allocateWeights, centsToDecimalString, toCents } from './allocation.ts'

describe('toCents', () => {
  it('accepts exact cents', () => {
    assert.equal(toCents('10'), 1000)
    assert.equal(toCents('10.5'), 1050)
    assert.equal(toCents('10.50'), 1050)
    assert.equal(toCents('10.500'), 1050)
    assert.equal(toCents('R 12.30'), 1230)
  })

  it('rejects sub-cent values and junk', () => {
    assert.equal(toCents('10.005'), null)
    assert.equal(toCents('NaN'), null)
    assert.equal(toCents('abc'), null)
    assert.equal(toCents(''), null)
  })
})

describe('allocateEqual', () => {
  it('splits 100.00 among 7 with at most one cent difference', () => {
    const users = ['a', 'b', 'c', 'd', 'e', 'f', 'g']
    const shares = allocateEqual(10_000, users)
    const values = Object.values(shares)
    assert.equal(sum(values), 10_000)
    assert.equal(Math.max(...values) - Math.min(...values), 1)
  })

  it('is independent of input order', () => {
    const users = ['a', 'b', 'c', 'd', 'e']
    const baseline = allocateEqual(1701, users)
    assert.deepEqual(allocateEqual(1701, ['e', 'c', 'a', 'd', 'b']), baseline)
  })

  it('gives the extra cents to the lowest user ids', () => {
    const shares = allocateEqual(301, ['b', 'a', 'c'])
    assert.deepEqual(shares, { a: 101, b: 100, c: 100 })
  })

  it('returns nothing for impossible splits', () => {
    assert.deepEqual(allocateEqual(2, ['a', 'b', 'c', 'd']), {})
  })
})

describe('allocateWeights', () => {
  it('splits by percentage', () => {
    assert.deepEqual(allocateWeights(20_000, [50, 30, 20]), [10_000, 6_000, 4_000])
  })

  it('splits by shares 1:2:3', () => {
    assert.deepEqual(allocateWeights(12_000, [1, 2, 3]), [2_000, 4_000, 6_000])
  })

  it('sums to the total with mixed remainders', () => {
    const floors = allocateWeights(10_000, [1, 1, 1, 1, 3])
    assert.equal(sum(floors), 10_000)
    assert.equal(Math.min(...floors) > 0, true)
  })
})

function sum(values: number[]): number {
  return values.reduce((total, value) => total + value, 0)
}

describe('centsToDecimalString', () => {
  it('formats cents', () => {
    assert.equal(centsToDecimalString(1429), '14.29')
    assert.equal(centsToDecimalString(5), '0.05')
  })
})
