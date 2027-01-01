import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { buildSplitsPayload, draftStateFromEntry, type SplitDraftState } from './splitPayload.ts'

const EMPTY_STATE: SplitDraftState = {
  equalMembers: 'all',
  fullUserId: '',
  percentages: {},
  exactAmounts: {},
  weights: {},
}

describe('buildSplitsPayload', () => {
  it('equal among everyone sends an empty splits list', () => {
    const result = buildSplitsPayload('equal', '50.00', members(['a', 'b']), {
      ...EMPTY_STATE,
      equalMembers: 'all',
    })
    assert.deepEqual(result, { ok: true, split_type: 'equal', splits: [] })
  })

  it('equal among a subset sends the selected members explicitly', () => {
    const result = buildSplitsPayload('equal', '50.00', members(['a', 'b', 'c']), {
      ...EMPTY_STATE,
      equalMembers: ['b', 'c'],
    })
    assert.deepEqual(result, {
      ok: true,
      split_type: 'equal',
      splits: [{ user_id: 'b' }, { user_id: 'c' }],
    })
  })

  it('requires at least one selected member', () => {
    const result = buildSplitsPayload('equal', '50.00', members(['a', 'b']), {
      ...EMPTY_STATE,
      equalMembers: [],
    })
    assert.equal(result.ok, false)
  })

  it('50/30/20 of 200 is a valid percentage split', () => {
    const result = buildSplitsPayload('percentage', '200.00', members(['a', 'b', 'c']), {
      ...EMPTY_STATE,
      percentages: { a: '50', b: '30', c: '20' },
    })
    assert.deepEqual(result, {
      ok: true,
      split_type: 'percentage',
      splits: [
        { user_id: 'a', percentage: '50' },
        { user_id: 'b', percentage: '30' },
        { user_id: 'c', percentage: '20' },
      ],
    })
  })

  it('rejects percentages that do not total exactly 100', () => {
    for (const percentages of [
      { a: '50', b: '29.99', c: '20' },
      { a: '50', b: '30', c: '20.01' },
    ]) {
      const result = buildSplitsPayload('percentage', '200.00', members(['a', 'b', 'c']), {
        ...EMPTY_STATE,
        percentages,
      })
      assert.equal(result.ok, false)
    }
  })

  it('omits members with zero percentage', () => {
    const result = buildSplitsPayload('percentage', '100.00', members(['a', 'b']), {
      ...EMPTY_STATE,
      percentages: { a: '100', b: '0' },
    })
    assert.equal(result.ok, true)
    if (result.ok) assert.deepEqual(result.splits, [{ user_id: 'a', percentage: '100' }])
  })

  it('exact amounts must sum exactly to the total', () => {
    const ok = buildSplitsPayload('exact', '200.00', members(['a', 'b', 'c']), {
      ...EMPTY_STATE,
      exactAmounts: { a: '100.00', b: '60.00', c: '40.00' },
    })
    assert.equal(ok.ok, true)
    const short = buildSplitsPayload('exact', '200.00', members(['a', 'b']), {
      ...EMPTY_STATE,
      exactAmounts: { a: '199.99' },
    })
    assert.match(short.ok ? '' : short.error, /differs|short|over/)
  })

  it('shares 1:2:3 sends the weights', () => {
    const result = buildSplitsPayload('shares', '120.00', members(['a', 'b', 'c']), {
      ...EMPTY_STATE,
      weights: { a: '1', b: '2', c: '3' },
    })
    assert.equal(result.ok, true)
    if (result.ok) assert.equal(result.split_type, 'shares')
  })

  it('full requires a member', () => {
    const result = buildSplitsPayload('full', '50.00', members(['a', 'b']), {
      ...EMPTY_STATE,
      fullUserId: '',
    })
    assert.equal(result.ok, false)
  })
})

describe('draftStateFromEntry', () => {
  it('restores an equal subset from stored splits', () => {
    const state = draftStateFromEntry('equal', ['a', 'b', 'c'], [
      { user_id: 'b', amount: '25.00' },
      { user_id: 'c', amount: '25.00' },
    ])
    assert.deepEqual(state.equalMembers, ['b', 'c'])
  })

  it('treats an equal split covering everyone as all', () => {
    const state = draftStateFromEntry('equal', ['a', 'b'], [
      { user_id: 'a', amount: '25.00' },
      { user_id: 'b', amount: '25.00' },
    ])
    assert.equal(state.equalMembers, 'all')
  })

  it('keeps the stored subset when counts match but members differ (former member replaced)', () => {
    // Group was A, B, C; C left and D joined. Stored participants: A, B, D —
    // same count as the current members, but D is not in the stored list.
    const state = draftStateFromEntry('equal', ['a', 'b', 'd'], [
      { user_id: 'a', amount: '30.00' },
      { user_id: 'b', amount: '30.00' },
      { user_id: 'c', amount: '30.00' },
    ])
    assert.deepEqual(state.equalMembers, ['a', 'b', 'c'])
  })

  it('restores percentages, exact amounts and weights', () => {
    const percentages = draftStateFromEntry('percentage', ['a', 'b', 'c'], [
      { user_id: 'a', percentage: '50.00' },
      { user_id: 'b', percentage: '30.00' },
      { user_id: 'c', percentage: '20.00' },
    ])
    assert.deepEqual(percentages.percentages, { a: '50.00', b: '30.00', c: '20.00' })

    const weights = draftStateFromEntry('shares', ['a', 'b'], [
      { user_id: 'a', weight: '1.00' },
      { user_id: 'b', weight: '2.00' },
    ])
    assert.deepEqual(weights.weights, { a: '1.00', b: '2.00' })
  })
})

function members(ids: string[]) {
  return ids.map((user_id) => ({ user_id }))
}
