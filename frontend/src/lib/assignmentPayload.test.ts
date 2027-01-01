import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  assigneesFromSaved,
  buildAssignmentPayload,
  sharesFromAssignees,
} from './assignmentPayload.ts'

describe('sharesFromAssignees', () => {
  it('maps a single assignee to a full share without needing item ids', () => {
    assert.deepEqual(sharesFromAssignees(['c']), [
      { user_id: 'c', share_type: 'full' },
    ])
  })

  it('maps two or more assignees to an equal split among exactly those people', () => {
    assert.deepEqual(sharesFromAssignees(['b', 'c']), [
      { user_id: 'b', share_type: 'equal' },
      { user_id: 'c', share_type: 'equal' },
    ])
  })

  it('keeps every assignee in a five-member subset', () => {
    const shares = sharesFromAssignees(['a', 'b', 'c', 'd', 'e'])
    assert.equal(shares.length, 5)
    assert.equal(shares.some((share) => share.share_type !== 'equal'), false)
  })

  it('returns no shares when nobody is selected', () => {
    assert.deepEqual(sharesFromAssignees([]), [])
  })
})

describe('buildAssignmentPayload (assign endpoint)', () => {
  it('requires a line item id or key mapping', () => {
    const result = buildAssignmentPayload([{ key: '1', assignees: ['c'] }])
    assert.equal(result.ok, false)
    if (!result.ok) {
      assert.equal(result.error, 'Save the items before assigning them')
    }
  })

  it('builds one assignment per saved item', () => {
    const result = buildAssignmentPayload(
      [{ key: '1', assignees: ['c'] }],
      { '1': 'item-1' },
    )
    assert.deepEqual(result, {
      ok: true,
      assignments: [
        { line_item_id: 'item-1', shares: [{ user_id: 'c', share_type: 'full' }] },
      ],
    })
  })

  it('rejects an item with no assignees', () => {
    const result = buildAssignmentPayload(
      [{ key: '1', id: 'item-1', assignees: [] }],
    )
    assert.equal(result.ok, false)
  })

  it('rejects an empty item list', () => {
    assert.equal(buildAssignmentPayload([]).ok, false)
  })
})

describe('assigneesFromSaved', () => {
  it('reads every stored assignment (full, all-member or subset)', () => {
    assert.deepEqual(
      assigneesFromSaved([
        { user_id: 'c', share_type: 'full', share_amount: '30.00' },
      ]),
      ['c'],
    )
    assert.deepEqual(
      assigneesFromSaved([
        { user_id: 'a', share_type: 'equal', share_amount: '10.00' },
        { user_id: 'b', share_type: 'equal', share_amount: '10.00' },
        { user_id: 'c', share_type: 'equal', share_amount: '10.00' },
      ]),
      ['a', 'b', 'c'],
    )
    assert.deepEqual(assigneesFromSaved(undefined), [])
  })
})
