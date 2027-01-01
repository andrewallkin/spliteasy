import { useMemo } from 'react'

import { Avatar } from '@/components/ui/Avatar'
import { Field } from '@/components/ui/Field'
import { Input } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Select } from '@/components/ui/Select'
import type { SplitMode, SplitDraftState } from '@/lib/splitPayload'
import { allocateEqual, allocateWeights, centsToDecimalString, toCents } from '@/utils/allocation'
import { formatCurrency } from '@/utils/currency'

export type SplitEditorMember = {
  user_id: string
  display_name: string
  profile_picture?: string | null
}

export const SPLIT_MODE_OPTIONS: Array<{ value: SplitMode; label: string }> = [
  { value: 'equal', label: 'Equal' },
  { value: 'full', label: 'Full' },
  { value: 'percentage', label: 'Custom %' },
  { value: 'exact', label: 'Exact' },
  { value: 'shares', label: 'Shares' },
]

/**
 * One reusable per-member split editor for creating and editing manual
 * expenses in groups of two or more members. Supports equal (all or a subset),
 * full, percentage, exact-amount and shares splits, with a live preview that
 * matches what the backend will save.
 */
export function SplitEditor({
  mode,
  state,
  members,
  amount,
  currentUserId,
  disabled,
  onModeChange,
  onStateChange,
}: {
  mode: SplitMode
  state: SplitDraftState
  members: SplitEditorMember[]
  amount: string
  currentUserId?: string
  disabled?: boolean
  onModeChange: (mode: SplitMode) => void
  onStateChange: (state: SplitDraftState) => void
}) {
  const memberIds = useMemo(() => members.map((member) => member.user_id), [members])
  const totalCents = toCents(amount) ?? 0

  const selectedEqualIds =
    state.equalMembers === 'all' ? memberIds : state.equalMembers

  const preview = useMemo(() => {
    if (totalCents <= 0) return null
    if (mode === 'equal') {
      if (selectedEqualIds.length === 0) return null
      const allocated = allocateEqual(totalCents, selectedEqualIds)
      if (Object.keys(allocated).length === 0) return null
      return allocated
    }
    if (mode === 'full') return null
    const rows: Array<{ uid: string; weight: number }> = []
    const values =
      mode === 'percentage'
        ? state.percentages
        : mode === 'exact'
          ? state.exactAmounts
          : state.weights
    for (const member of members) {
      const text = (values[member.user_id] ?? '').trim()
      if (text === '' || Number(text) === 0) continue
      const parsed = Number(text)
      if (!Number.isFinite(parsed) || parsed <= 0) continue
      rows.push({ uid: member.user_id, weight: parsed })
    }
    if (rows.length === 0) return null
    // The backend sorts participants by user id before allocating; mirror that
    // so the preview always matches what will be saved.
    rows.sort((a, b) => (a.uid < b.uid ? -1 : a.uid > b.uid ? 1 : 0))
    if (mode === 'exact') {
      // Exact amounts are used as typed; no proportional rescaling.
      const out: Record<string, number> = {}
      for (const row of rows) out[row.uid] = Math.round(row.weight * 100)
      return out
    }
    const floors = allocateWeights(totalCents, rows.map((row) => row.weight))
    if (floors.length === 0) return null
    const out: Record<string, number> = {}
    rows.forEach((row, index) => {
      out[row.uid] = floors[index]
    })
    return out
  }, [mode, members, selectedEqualIds, state.exactAmounts, state.percentages, state.weights, totalCents])

  function patch(partial: Partial<SplitDraftState>) {
    onStateChange({ ...state, ...partial })
  }

  const totalLabel =
    mode === 'percentage'
      ? `${sumOfValues(state.percentages)}% of 100%`
      : mode === 'exact'
        ? `${formatSum(state.exactAmounts)} of R${(totalCents / 100).toFixed(2)}`
        : `${sumOfValues(state.weights)} total shares`

  const remainingLabel =
    mode === 'percentage'
      ? remaining(state.percentages, 100)
      : mode === 'exact'
        ? remainingCents(state.exactAmounts, totalCents)
        : null

  return (
    <div className="space-y-3">
      <Field label="How to split?">
        <SegmentedControl
          value={mode}
          onChange={(next) => {
            onModeChange(next)
            if (next === 'equal' && state.equalMembers === 'all') {
              patch({ equalMembers: 'all' })
            }
          }}
          options={SPLIT_MODE_OPTIONS}
          disabled={disabled}
          aria-label="How to split"
        />
      </Field>

      {mode === 'equal' && (
        <Field label="Split between">
          <div className="flex flex-wrap gap-1.5">
            {members.map((member) => {
              const active = selectedEqualIds.includes(member.user_id)
              return (
                <button
                  key={member.user_id}
                  type="button"
                  disabled={disabled}
                  onClick={() => {
                    const current = new Set(selectedEqualIds)
                    if (current.has(member.user_id)) {
                      if (current.size > 1) current.delete(member.user_id)
                    } else {
                      current.add(member.user_id)
                    }
                    const next = Array.from(current)
                    patch({ equalMembers: next.length === memberIds.length ? 'all' : next })
                  }}
                  className={`flex min-h-[44px] items-center gap-1.5 rounded-full border-[1.5px] px-3 py-1.5 text-xs font-bold transition ${
                    active
                      ? 'border-violet-400 bg-violet-50 text-violet-700'
                      : 'border-line bg-white text-ink-secondary'
                  }`}
                >
                  <Avatar name={member.display_name} colorKey={member.user_id} size="xs" />
                  {member.display_name}
                  {member.user_id === currentUserId ? ' (you)' : ''}
                </button>
              )
            })}
          </div>
        </Field>
      )}

      {mode === 'full' && (
        <Field label="Who owes the full amount">
          <Select
            value={state.fullUserId}
            onChange={(event) => patch({ fullUserId: event.target.value })}
            disabled={disabled}
          >
            <option value="">Select a person</option>
            {members.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.display_name}
                {member.user_id === currentUserId ? ' (you)' : ''}
              </option>
            ))}
          </Select>
        </Field>
      )}

      {(mode === 'percentage' || mode === 'exact' || mode === 'shares') && (
        <Field
          label={
            mode === 'percentage'
              ? 'Percentage per person'
              : mode === 'exact'
                ? 'Amount per person'
                : 'Shares per person'
          }
        >
          <div className="space-y-2">
            {members.map((member) => (
              <div key={member.user_id} className="flex items-center gap-3">
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <Avatar name={member.display_name} colorKey={member.user_id} size="xs" />
                  <span className="min-w-0 truncate text-sm font-semibold text-ink">
                    {member.display_name}
                    {member.user_id === currentUserId ? ' (you)' : ''}
                  </span>
                </div>
                <div className="w-28 shrink-0">
                  <Input
                    inputMode="decimal"
                    placeholder={mode === 'percentage' ? '%' : mode === 'shares' ? '1' : '0.00'}
                    value={
                      mode === 'percentage'
                        ? state.percentages[member.user_id] ?? ''
                        : mode === 'exact'
                          ? state.exactAmounts[member.user_id] ?? ''
                          : state.weights[member.user_id] ?? ''
                    }
                    onChange={(event) => {
                      const values =
                        mode === 'percentage'
                          ? { ...state.percentages, [member.user_id]: event.target.value }
                          : mode === 'exact'
                            ? { ...state.exactAmounts, [member.user_id]: event.target.value }
                            : { ...state.weights, [member.user_id]: event.target.value }
                      patch(
                        mode === 'percentage'
                          ? { percentages: values }
                          : mode === 'exact'
                            ? { exactAmounts: values }
                            : { weights: values },
                      )
                    }}
                    disabled={disabled}
                  />
                </div>
                {preview && preview[member.user_id] != null && (
                  <span className="w-20 shrink-0 text-right text-sm font-semibold tabular-nums text-ink">
                    {formatCurrency(preview[member.user_id] / 100)}
                  </span>
                )}
              </div>
            ))}
            <div className="flex justify-between text-xs text-ink-tertiary">
              <span>{totalLabel}</span>
              {remainingLabel != null && remainingLabel !== '' && <span>{remainingLabel}</span>}
            </div>
          </div>
        </Field>
      )}

      {preview && totalCents > 0 && (
        <div className="space-y-1 rounded-3xl border-[1.5px] border-line bg-surface-secondary/60 p-4">
          <p className="text-xs font-bold uppercase tracking-wider text-ink-tertiary">Split preview</p>
          {members.map((member) => (
            <div key={member.user_id} className="flex justify-between text-sm">
              <span className="text-ink-secondary">
                {member.display_name}
                {member.user_id === currentUserId ? ' (you)' : ''}
              </span>
              <span className="font-semibold tabular-nums text-ink">
                {preview[member.user_id] != null
                  ? formatCurrency(preview[member.user_id] / 100)
                  : '—'}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function sumOfValues(values: Record<string, string>): string {
  const sum = Object.values(values).reduce(
    (total, text) => total + (Number(text) || 0),
    0,
  )
  return sum.toFixed(2)
}

function remaining(values: Record<string, string>, target: number): string | null {
  const sum = Object.values(values).reduce((total, text) => total + (Number(text) || 0), 0)
  const remaining = target - sum
  if (Math.abs(remaining) < 0.005) return null
  return remaining > 0 ? `${remaining.toFixed(2)}% still to allocate` : `${(-remaining).toFixed(2)}% over`
}

function formatSum(values: Record<string, string>): string {
  const sum = Object.values(values).reduce(
    (total, text) => total + (Number(text) || 0),
    0,
  )
  return `R${sum.toFixed(2)}`
}

function remainingCents(values: Record<string, string>, totalCents: number): string | null {
  const sumCents = Object.values(values).reduce(
    (total, text) => total + Math.round((Number(text) || 0) * 100),
    0,
  )
  const remaining = totalCents - sumCents
  if (Math.abs(remaining) < 1) return null
  return remaining > 0
    ? `${centsToDecimalString(remaining)} still to allocate`
    : `${centsToDecimalString(-remaining)} over`
}
