import { Avatar } from '@/components/ui/Avatar'
import { SegmentedControl } from '@/components/ui/SegmentedControl'

/**
 * Shared "Assign to" controls for receipt line items, used by both the upload
 * flow and the receipt edit sheet. Supports any group size: equal among all
 * current members, or an equal split among any non-empty subset (a subset of
 * one is stored as a full assignment).
 */

export type ItemAssignState = {
  mode: 'all' | 'custom'
  /** User ids selected for the custom subset. */
  selected: string[]
}

export function assignStateFor(
  item: {
    assigneeMode?: 'equal' | 'custom'
    customAssignees?: string[]
    assignees?: string[]
  },
  members: { user_id: string }[],
): ItemAssignState {
  const memberIds = members.map((member) => member.user_id)
  const stored = item.assignees ?? item.customAssignees ?? []
  const meaningful = stored.filter((uid) => memberIds.includes(uid))
  if (item.assigneeMode === 'custom' || meaningful.length !== memberIds.length) {
    return { mode: 'custom', selected: meaningful.length > 0 ? meaningful : [...memberIds] }
  }
  return { mode: 'all', selected: [...memberIds] }
}

/** Convert an ItemAssignState into the plain assignee list for the payload. */
export function assigneesFromState(
  state: ItemAssignState,
  memberIds: string[],
): string[] {
  if (state.mode === 'all') return [...memberIds]
  return Array.from(new Set(state.selected))
}

export function ItemAssignControls({
  value,
  members,
  onChange,
  disabled,
}: {
  value: ItemAssignState
  members: { user_id: string; display_name: string; profile_picture?: string | null }[]
  onChange: (next: ItemAssignState) => void
  disabled?: boolean
}) {
  return (
    <div className="space-y-2">
      <SegmentedControl
        value={value.mode}
        onChange={(nextMode) => {
          if (nextMode === 'all') {
            onChange({ mode: 'all', selected: members.map((m) => m.user_id) })
          } else {
            onChange({ mode: 'custom', selected: [...members.map((m) => m.user_id)] })
          }
        }}
        options={[
          { value: 'all', label: 'Everyone' },
          { value: 'custom', label: 'Custom' },
        ]}
        size="md"
        disabled={disabled}
        aria-label="Assign to"
      />
      {value.mode === 'custom' && (
        <div className="flex flex-wrap gap-1.5">
          {members.map((member) => {
            const active = value.selected.includes(member.user_id)
            return (
              <button
                key={member.user_id}
                type="button"
                disabled={disabled}
                onClick={() => {
                  const current = new Set(value.selected)
                  if (current.has(member.user_id)) {
                    if (current.size > 1) current.delete(member.user_id)
                  } else {
                    current.add(member.user_id)
                  }
                  onChange({ mode: 'custom', selected: Array.from(current) })
                }}
                className={`flex min-h-[44px] items-center gap-1.5 rounded-full border-[1.5px] px-3 py-1.5 text-xs font-bold transition ${
                  active
                    ? 'border-violet-400 bg-violet-50 text-violet-700'
                    : 'border-line bg-white text-ink-secondary'
                }`}
              >
                <Avatar name={member.display_name} colorKey={member.user_id} size="xs" />
                {member.display_name}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
