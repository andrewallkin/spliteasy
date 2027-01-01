import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { assigneesFromSaved, buildAssignmentPayload } from './assignmentPayload.ts'

describe('buildAssignmentPayload', () => {
  it('maps a single assignee to a full share', () => {
    const result = buildAssignmentPayload([
      { key: '1', id: 'item-1', assignees: ['c'] },
    ])
    assert.deepEqual(result, {
      ok: true,
      assignments: [
        { line_item_id: 'item-1', shares: [{ user_id: 'c', share_type: 'full' }] },
      ],
    })
  })

  it('maps two or more assignees to an equal split among exactly those people', () => {
    const result = buildAssignmentPayload([
      { key: '1', id: 'item-1', assignees: ['b', 'c'] },
    ])
    assert.deepEqual(result, {
      ok: true,
      assignments: [
        {
          line_item_id: 'item-1',
          shares: [
            { user_id: 'b', share_type: 'equal' },
            { user_id: 'c', share_type: 'equal' },
          ],
        },
      ],
    })
  })

  it('keeps every assignee in a five-member subset', () => {
    const result = buildAssignmentPayload([
      { key: '1', id: 'item-1', assignees: ['a', 'b', 'c', 'd', 'e'] },
    ])
    assert.equal(result.ok, true)
    if (result.ok) {
      assert.equal(result.assignments[0].shares.length, 5)
      assert.equal(
        result.assignments[0].shares.some((share) => share.share_type !== 'equal'),
        false,
      )
    }
  })

  it('rejects an item with no assignees', () => {
    const result = buildAssignmentPayload([
      { key: '1', id: 'item-1', assignees: [] },
    ])
    assert.equal(result.ok, false)
  })

  it('rejects an empty item list', () => {
    assert.equal(buildAssignmentPayload([]).ok, false)
  })

  it('falls back to the key-to-id mapping for unsaved items', () => {
    const result = buildAssignmentPayload(
      [{ key: 'new-1', assignees: ['a', 'b'] }],
      { 'new-1': 'saved-id-1' },
    )
    assert.equal(result.ok, true)
    if (result.ok) assert.equal(result.assignments[0].line_item_id, 'saved-id-1')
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
