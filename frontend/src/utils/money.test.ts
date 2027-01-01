import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { parseMoneyInput } from './money.ts'

describe('parseMoneyInput', () => {
  it('accepts exact cents', () => {
    assert.equal(parseMoneyInput('10').ok, true)
    assert.equal(parseMoneyInput('10.5')?.ok, true)
    assert.equal(parseMoneyInput('10.500')?.ok, true)
    assert.equal(parseMoneyInput('R 12.30')?.ok, true)
  })

  it('accepts 10.500 as 10.50', () => {
    const result = parseMoneyInput('10.500')
    assert.equal(result.ok, true)
    if (result.ok) assert.equal(result.text, '10.50')
  })

  it('rejects sub-cent values', () => {
    assert.match(message(parseMoneyInput('10.005')), /at most 2 decimal places/)
  })

  it('rejects non-numeric junk', () => {
    assert.equal(parseMoneyInput('NaN').ok, false)
    assert.equal(parseMoneyInput('Infinity').ok, false)
  })

  it('rejects values beyond the Numeric(10,2) maximum', () => {
    assert.match(message(parseMoneyInput('100000000.00')), /at most/)
  })

  it('rejects empty input', () => {
    assert.equal(parseMoneyInput('   ').ok, false)
  })
})

function message(result: ReturnType<typeof parseMoneyInput>): string {
  return result.ok ? '' : result.error
}
