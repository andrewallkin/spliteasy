/**
 * Pure builders and validators for manual entry split payloads.
 * Mirrors the backend's split rules in backend/app/api/routes/entries.py.
 */

export type SplitMode = 'equal' | 'full' | 'percentage' | 'exact' | 'shares'

export type MemberLike = { user_id: string }

export type SplitDraftState = {
  /** equal: empty means all members; otherwise the selected subset. */
  equalMembers: string[] | 'all'
  fullUserId: string
  /** user_id -> percentage text, per member */
  percentages: Record<string, string>
  /** user_id -> exact amount text */
  exactAmounts: Record<string, string>
  /** user_id -> shares weight text */
  weights: Record<string, string>
}

export type SplitRow =
  | { user_id: string }
  | { user_id: string; percentage: string }
  | { user_id: string; amount: string }
  | { user_id: string; weight: string }

export type SplitPayloadResult =
  | { ok: true; split_type: string; splits: SplitRow[] }
  | { ok: false; error: string }

function parseCents(text: string): number | null {
  const trimmed = text.trim()
  if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) return null
  return Math.round(Number(trimmed) * 100)
}

/** Build the API `splits` payload; validates against the backend's rules. */
export function buildSplitsPayload(
  mode: SplitMode,
  totalAmount: string,
  members: MemberLike[],
  state: SplitDraftState,
): SplitPayloadResult {
  const totalCents = parseCents(totalAmount)
  if (totalCents == null || totalCents <= 0) {
    return { ok: false, error: 'Amount must be a positive number' }
  }

  if (mode === 'equal') {
    if (state.equalMembers === 'all') {
      return { ok: true, split_type: 'equal', splits: [] }
    }
    const members_ = Array.from(new Set(state.equalMembers))
    if (members_.length === 0) {
      return { ok: false, error: 'Choose at least one person to split with' }
    }
    const memberSet = new Set(members.map((m) => m.user_id))
    if (members_.some((uid) => !memberSet.has(uid))) {
      return { ok: false, error: 'Split users must be group members' }
    }
    return {
      ok: true,
      split_type: 'equal',
      splits: members_.map((user_id) => ({ user_id })),
    }
  }

  if (mode === 'full') {
    if (!state.fullUserId) {
      return { ok: false, error: 'Pick the member who owes the full amount' }
    }
    return { ok: true, split_type: 'full', splits: [{ user_id: state.fullUserId }] }
  }

  if (mode === 'percentage') {
    const rows: Array<{ user_id: string; percentage: string }> = []
    let sum = 0
    for (const member of members) {
      const text = (state.percentages[member.user_id] ?? '').trim()
      if (text === '' || Number(text) === 0) continue // zero shares are omitted
      if (!/^\d+(\.\d{1,2})?$/.test(text) || Number(text) > 100) {
        return { ok: false, error: `Enter a percentage between 0 and 100 for ${member.user_id}` }
      }
      sum += Number(text)
      rows.push({ user_id: member.user_id, percentage: text })
    }
    if (rows.length === 0) {
      return { ok: false, error: 'Give at least one person a share' }
    }
    // Percentages are sent as 2-decimal values; compare in cents of percent.
    const sumHundredths = Math.round(sum * 100)
    if (sumHundredths !== 10_000) {
      return {
        ok: false,
        error: `Percentages add up to ${(sumHundredths / 100).toFixed(2)}% — they must total exactly 100%`,
      }
    }
    return { ok: true, split_type: 'percentage', splits: rows }
  }

  if (mode === 'exact') {
    const rows: Array<{ user_id: string; amount: string }> = []
    let sumCents = 0
    for (const member of members) {
      const text = (state.exactAmounts[member.user_id] ?? '').trim()
      if (text === '' || Number(text) === 0) continue
      const cents = parseCents(text)
      if (cents == null || cents <= 0) {
        return { ok: false, error: 'Each amount must have at most 2 decimal places' }
      }
      sumCents += cents
      rows.push({ user_id: member.user_id, amount: text })
    }
    if (rows.length === 0) {
      return { ok: false, error: 'Give at least one person an amount' }
    }
    if (sumCents !== totalCents) {
      const difference = Math.abs(sumCents - totalCents) / 100
      return {
        ok: false,
        error: `Amounts total R${(sumCents / 100).toFixed(2)} — R${difference.toFixed(2)} ${
          sumCents < totalCents ? 'short of' : 'over'
        } the expense total`,
      }
    }
    return { ok: true, split_type: 'exact', splits: rows }
  }

  // shares
  const rows: Array<{ user_id: string; weight: string }> = []
  for (const member of members) {
    const text = (state.weights[member.user_id] ?? '').trim()
    if (text === '' || Number(text) === 0) continue
    if (!/^\d+(\.\d{1,2})?$/.test(text) || Number(text) > 1000) {
      return { ok: false, error: 'Weights must be positive numbers up to 1000' }
    }
    rows.push({ user_id: member.user_id, weight: text })
  }
  if (rows.length === 0) {
    return { ok: false, error: 'Give at least one person a share' }
  }
  return { ok: true, split_type: 'shares', splits: rows }
}

/** Initial draft state restored from a stored entry (for the edit sheet). */
export function draftStateFromEntry(
  splitType: string,
  memberIds: string[],
  splits: Array<{ user_id: string; percentage?: string | null; amount?: string; weight?: string | null }>,
): SplitDraftState {
  const base: SplitDraftState = {
    equalMembers: 'all',
    fullUserId: '',
    percentages: {},
    exactAmounts: {},
    weights: {},
  }
  if (splitType === 'equal') {
    // "All" only when every stored participant is a current member AND every
    // current member is a stored participant. Counts can lie: a departed
    // member replaced by a new one keeps the count equal but the sets differ.
    const storedIds = splits.map((split) => split.user_id)
    const isAll =
      storedIds.length === memberIds.length &&
      storedIds.every((id) => memberIds.includes(id)) &&
      memberIds.every((id) => storedIds.includes(id))
    base.equalMembers = isAll ? 'all' : storedIds
  } else if (splitType === 'full') {
    base.fullUserId = splits[0]?.user_id ?? ''
  } else if (splitType === 'percentage') {
    for (const split of splits) {
      if (split.percentage != null) {
        base.percentages[split.user_id] = String(split.percentage)
      }
    }
  } else if (splitType === 'exact') {
    for (const split of splits) {
      if (split.amount) {
        base.exactAmounts[split.user_id] = split.amount
      }
    }
  } else if (splitType === 'shares') {
    for (const split of splits) {
      if (split.weight != null) {
        base.weights[split.user_id] = String(split.weight)
      }
    }
  }
  return base
}
