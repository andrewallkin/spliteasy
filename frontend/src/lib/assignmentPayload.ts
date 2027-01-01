/**
 * Pure builder for receipt item assignment payloads — used by both the upload
 * flow and the receipt edit sheet so 3+ member groups behave identically.
 */

export type AssignableItem = {
  /** Saved backend line item id, if known yet. */
  id?: string
  /** Key used while editing (equals id for saved items). */
  key: string
  /** The members who share this item. One person = full, two or more = equal. */
  assignees: string[]
}

export type AssignmentShare = { user_id: string; share_type: 'full' | 'equal' }

/**
 * Convert an assignee list into the `shares` payload for the atomic save:
 * one person → full, two or more → equal for exactly those people.
 * The atomic PUT carries shares on each item, so no line-item ids are needed.
 */
export function sharesFromAssignees(assignees: string[]): AssignmentShare[] {
  const unique = Array.from(new Set(assignees))
  if (unique.length === 0) return []
  if (unique.length === 1) {
    return [{ user_id: unique[0], share_type: 'full' }]
  }
  return unique.map((user_id) => ({ user_id, share_type: 'equal' }))
}

export type AssignmentPayload = { line_item_id: string; shares: AssignmentShare[] }

export type AssignmentBuildResult =
  | { ok: true; assignments: AssignmentPayload[] }
  | { ok: false; error: string }

/**
 * Build the per-item assignment payload from each item's own assignees.
 * Requires at least one item and at least one assignee per item.
 */
export function buildAssignmentPayload(
  items: AssignableItem[],
  lineItemIdsByKey?: Record<string, string>,
): AssignmentBuildResult {
  if (items.length === 0) {
    return { ok: false, error: 'Add at least one line item' }
  }
  const assignments: AssignmentPayload[] = []
  for (const item of items) {
    const assignees = Array.from(new Set(item.assignees))
    if (assignees.length === 0) {
      return { ok: false, error: 'Choose at least one person for every item' }
    }
    const lineItemId = item.id ?? lineItemIdsByKey?.[item.key]
    if (!lineItemId) {
      return { ok: false, error: 'Save the items before assigning them' }
    }
    if (assignees.length === 1) {
      assignments.push({
        line_item_id: lineItemId,
        shares: [{ user_id: assignees[0], share_type: 'full' }],
      })
    } else {
      assignments.push({
        line_item_id: lineItemId,
        shares: assignees.map((user_id) => ({ user_id, share_type: 'equal' })),
      })
    }
  }
  return { ok: true, assignments }
}

/** Assignee list stored on a backend item, from the `assignments` payload. */
export function assigneesFromSaved(assignments?: { user_id: string }[]): string[] {
  if (!assignments || assignments.length === 0) return []
  return assignments.map((assignment) => assignment.user_id)
}
