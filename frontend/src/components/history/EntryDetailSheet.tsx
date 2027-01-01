import { useEffect, useMemo, useState } from 'react'

import {
  deleteEntry,
  getEntry,
  getGroupMembers,
  markEntryPaid,
  unmarkEntryPaid,
  updateEntry,
} from '@/api/groups'
import { SplitEditor } from '@/components/expenses/SplitEditor'
import { BottomSheet } from '@/components/ui/BottomSheet'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Field } from '@/components/ui/Field'
import { Input } from '@/components/ui/Input'
import { LoadingSpinner } from '@/components/ui/LoadingSpinner'
import { PencilSquareIcon } from '@/components/ui/icons'
import { TypeBadge } from '@/components/ui/TypeBadge'
import { useAuth } from '@/context/AuthContext'
import { useToast } from '@/context/ToastContext'
import type { GroupHistoryItem, GroupMember, ManualEntryDetail } from '@/types/models'
import { formatCurrency } from '@/utils/currency'
import { getBalanceChangeDetail, getErrorMessage } from '@/utils/errors'
import { isMoneyTextValid, parseMoneyInput } from '@/utils/money'

import {
  formatHistoryDate,
  formatHistoryTime,
  type RequestConfirm,
  toSplitMode,
} from './historyFormat'
import { displayNameFor, entryHasPaidSplits, MarkPaidButtons, SplitLineRow, splitTypeCaption } from './historyShared'
import {
  buildSplitsPayload,
  draftStateFromEntry,
  type SplitDraftState,
  type SplitMode,
} from '@/lib/splitPayload'

export function EntryDetailModal({
  isOpen,
  entry,
  members,
  isLoading,
  isSaving,
  isDeleting,
  canEdit,
  descriptionDraft,
  amountDraft,
  splitMode,
  splitState,
  paidBy,
  moneyError,
  onClose,
  onDescriptionChange,
  onAmountChange,
  onSplitModeChange,
  onSplitStateChange,
  onPaidByChange,
  onAmountBlur,
  onSave,
  onDelete,
  canMarkPaid,
  canUndoMarkPaid,
  isMarkPaidLoading,
  onMarkPaid,
  onUnmarkPaid,
  historyItem,
  currentUserId,
}: {
  isOpen: boolean
  entry: ManualEntryDetail | null
  members: GroupMember[]
  isLoading: boolean
  isSaving: boolean
  isDeleting: boolean
  canEdit: boolean
  descriptionDraft: string
  amountDraft: string
  splitMode: SplitMode
  splitState: SplitDraftState
  paidBy: string
  moneyError?: string | null
  onClose: () => void
  onDescriptionChange: (value: string) => void
  onAmountChange: (value: string) => void
  onSplitModeChange: (value: SplitMode) => void
  onSplitStateChange: (state: SplitDraftState) => void
  onPaidByChange: (value: string) => void
  onAmountBlur: () => void
  onSave: () => void
  onDelete: () => void
  canMarkPaid?: boolean
  canUndoMarkPaid?: boolean
  markPaidAmount?: string | null
  myShareAmount?: string | null
  isMarkPaidLoading?: boolean
  onMarkPaid?: () => void
  onUnmarkPaid?: () => void
  historyItem?: GroupHistoryItem | null
  currentUserId?: string
}) {
  const canEditStructure = canEdit && !entryHasPaidSplits(entry)
  const historyEntryData = historyItem?.type === 'entry' ? historyItem.data : null
  const metaSplits = historyEntryData && 'splits' in historyEntryData && Array.isArray(historyEntryData.splits)
    ? historyEntryData.splits
    : null
  const historySplitType = historyEntryData && 'split_type' in historyEntryData
    ? (historyEntryData.split_type as string | null | undefined)
    : undefined
  const splitTypeLabel = splitTypeCaption(historySplitType ?? entry?.split_type)

  const footer = entry ? (
    <div className="flex flex-wrap justify-end gap-2">
      <MarkPaidButtons
        canMarkPaid={canMarkPaid}
        canUndo={canUndoMarkPaid}
        isLoading={isMarkPaidLoading}
        onMark={() => onMarkPaid?.()}
        onUndo={() => onUnmarkPaid?.()}
      />
      <Button
        variant="soft-danger"
        onClick={onDelete}
        disabled={!canEdit || isSaving || isDeleting}
        size="sm"
      >
        {isDeleting ? 'Deleting...' : 'Delete'}
      </Button>
      <Button
        variant="dark"
        onClick={onSave}
        disabled={
          !canEdit
          || isSaving
          || isDeleting
          || !descriptionDraft.trim()
          || (canEditStructure && (!isMoneyTextValid(amountDraft) || Number(parseMoneyText(amountDraft)) <= 0))
        }
        size="sm"
      >
        {isSaving ? 'Saving...' : entryHasPaidSplits(entry) ? 'Save details' : 'Save changes'}
      </Button>
    </div>
  ) : undefined

  return (
    <BottomSheet
      isOpen={isOpen}
      onClose={onClose}
      title="Expense details"
      closeDisabled={isSaving || isDeleting}
      footer={footer}
    >
      {isLoading ? (
        <div className="flex justify-center py-16">
          <LoadingSpinner />
        </div>
      ) : !entry ? (
        <EmptyState
          title="Expense could not be loaded."
          icon={<PencilSquareIcon className="h-7 w-7" />}
          action={<Button variant="secondary" onClick={onClose}>Close</Button>}
        />
      ) : (
        <div className="space-y-4">
          <div className="rounded-3xl border-[1.5px] border-line bg-surface-secondary/50 p-4">
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <TypeBadge kind="entry" />
              <span className="text-xs text-ink-tertiary">
                {formatHistoryDate(entry.created_at)} · {formatHistoryTime(entry.created_at)}
              </span>
            </div>
            <p className="text-sm text-ink-secondary">
              <span className="font-bold text-ink">Paid by </span>
              {displayNameFor(paidBy, members)}
            </p>
            {metaSplits && metaSplits.length > 0 && (
              <ul className="mt-3 space-y-1 border-t border-line pt-3">
                {metaSplits.map((line) => (
                  <SplitLineRow
                    key={`${line.user_id ?? line.display_name}-${line.amount}`}
                    line={line}
                    currentUserId={currentUserId}
                  />
                ))}
              </ul>
            )}
            {splitTypeLabel && (
              <p className="mt-2 text-xs text-ink-tertiary">{splitTypeLabel}</p>
            )}
          </div>

          <Field label="Description" htmlFor="entryDescription">
            <Input
              id="entryDescription"
              value={descriptionDraft}
              onChange={(event) => onDescriptionChange(event.target.value)}
              maxLength={200}
              disabled={!canEdit || isSaving || isDeleting}
            />
          </Field>

          <Field
            label="Amount"
            htmlFor="entryAmount"
            error={amountDraft.trim() !== '' && !isMoneyTextValid(amountDraft) ? 'Amount must have at most 2 decimal places' : undefined}
          >
            <Input
              id="entryAmount"
              value={amountDraft}
              onChange={(event) => onAmountChange(event.target.value)}
              onBlur={onAmountBlur}
              inputMode="decimal"
              disabled={!canEditStructure || isSaving || isDeleting}
            />
          </Field>

          <Field label="Paid by" htmlFor="entryPaidBy">
            <select
              id="entryPaidBy"
              value={paidBy}
              onChange={(event) => onPaidByChange(event.target.value)}
              disabled={!canEditStructure || isSaving || isDeleting}
              className="h-12 w-full rounded-2xl border-[1.5px] border-field-border bg-field px-4 text-base text-ink outline-none transition-all duration-200 focus:border-pastel-purple focus:bg-white focus:ring-4 focus:ring-pastel-lavender/35 disabled:opacity-60"
            >
              {members.map((member) => (
                <option key={member.user_id} value={member.user_id}>
                  {member.display_name}
                </option>
              ))}
            </select>
          </Field>

          <SplitEditor
            mode={splitMode}
            state={splitState}
            members={members}
            amount={amountDraft}
            currentUserId={currentUserId}
            disabled={!canEditStructure || isSaving || isDeleting}
            onModeChange={onSplitModeChange}
            onStateChange={onSplitStateChange}
          />
          {moneyError && (
            <p className="mt-1.5 text-xs font-medium text-rose-500">{moneyError}</p>
          )}
        </div>
      )}
    </BottomSheet>
  )
}

function parseMoneyText(value: string): number {
  const parsed = parseMoneyInput(value)
  return parsed.ok ? parsed.value : 0
}


export function useExpenseEntryModal(
  loadHistory: () => Promise<void>,
  requestConfirm: RequestConfirm,
  onBalancesChanged?: () => void,
) {
  const { addToast } = useToast()
  const { user } = useAuth()
  const [selectedEntryRef, setSelectedEntryRef] = useState<{ groupId: string; entryId: string } | null>(null)
  const [selectedEntry, setSelectedEntry] = useState<ManualEntryDetail | null>(null)
  const [entryMembers, setEntryMembers] = useState<GroupMember[]>([])
  const [isEntryModalOpen, setIsEntryModalOpen] = useState(false)
  const [isEntryLoading, setIsEntryLoading] = useState(false)
  const [isSavingEntry, setIsSavingEntry] = useState(false)
  const [isDeletingEntry, setIsDeletingEntry] = useState(false)
  const [isMarkPaidLoading, setIsMarkPaidLoading] = useState(false)
  const [descriptionDraft, setDescriptionDraft] = useState('')
  const [amountDraft, setAmountDraft] = useState('')
  const [paidByDraft, setPaidByDraft] = useState('')
  const [splitModeDraft, setSplitModeDraft] = useState<SplitMode>('equal')
  const [splitStateDraft, setSplitStateDraft] = useState<SplitDraftState>({
    equalMembers: 'all',
    fullUserId: '',
    percentages: {},
    exactAmounts: {},
    weights: {},
  })
  const [moneyError, setMoneyError] = useState<string | null>(null)
  const [initialSnapshot, setInitialSnapshot] = useState<{
    amount: string
    paidBy: string
    mode: SplitMode
    state: SplitDraftState
  } | null>(null)

  useEffect(() => {
    if (!selectedEntry || entryMembers.length === 0) {
      return
    }

    setDescriptionDraft(selectedEntry.description)
    setAmountDraft(selectedEntry.total_amount)
    setPaidByDraft(selectedEntry.created_by)

    const splitMode = toSplitMode(selectedEntry.split_type)
    setSplitModeDraft(splitMode)
    const state = draftStateFromEntry(
      selectedEntry.split_type,
      entryMembers.map((member) => member.user_id),
      selectedEntry.splits,
    )
    setSplitStateDraft(state)
    setMoneyError(null)
    setInitialSnapshot({
      amount: selectedEntry.total_amount,
      paidBy: selectedEntry.created_by,
      mode: splitMode,
      state,
    })
  }, [selectedEntry, entryMembers])

  const canEdit = useMemo(() => {
    return Boolean(selectedEntry && selectedEntryRef && entryMembers.length > 0)
  }, [selectedEntry, selectedEntryRef, entryMembers.length])

  async function openEntryModal(item: GroupHistoryItem) {
    if (item.type !== 'entry') {
      return
    }
    setIsEntryModalOpen(true)
    setIsEntryLoading(true)
    const nextRef = { groupId: item.group_id, entryId: item.id }
    setSelectedEntryRef(nextRef)

    try {
      const [entry, members] = await Promise.all([
        getEntry(item.group_id, item.id),
        getGroupMembers(item.group_id),
      ])
      setSelectedEntry(entry)
      setEntryMembers(members)
    } catch (error) {
      setSelectedEntry(null)
      setEntryMembers([])
      addToast('error', getErrorMessage(error, 'Unable to load expense details'))
    } finally {
      setIsEntryLoading(false)
    }
  }

  function closeEntryModal(force = false) {
    if (!force && (isSavingEntry || isDeletingEntry)) {
      return
    }
    setIsEntryModalOpen(false)
    setSelectedEntryRef(null)
    setSelectedEntry(null)
    setEntryMembers([])
    setInitialSnapshot(null)
  }

  function structuralChanged(): boolean {
    if (!initialSnapshot || !selectedEntry) return true
    if (amountDraft !== initialSnapshot.amount) return true
    if (paidByDraft !== initialSnapshot.paidBy) return true
    if (splitModeDraft !== initialSnapshot.mode) return true
    const current = JSON.stringify(splitStateDraft)
    const initial = JSON.stringify(initialSnapshot.state)
    if (current !== initial) return true
    return false
  }

  async function onSaveEntry() {
    if (!selectedEntryRef || !selectedEntry) {
      return
    }
    if (!descriptionDraft.trim()) {
      addToast('error', 'Description is required')
      return
    }
    const structural = structuralChanged()
    const parsedAmount = parseMoneyInput(amountDraft)
    if (structural && !entryHasPaidSplits(selectedEntry)) {
      if (!parsedAmount.ok) {
        addToast('error', 'Amount must have at most 2 decimal places')
        return
      }
      if (parsedAmount.value <= 0) {
        addToast('error', 'Amount must be positive')
        return
      }
    }

    // When the participants are unchanged, omit `splits` so the backend
    // preserves the stored participants (including any departed members)
    // and recalculates the shares for the new total.
    const participantsChanged =
      JSON.stringify(splitStateDraft) !== JSON.stringify(initialSnapshot?.state)
    let payload: unknown
    if (entryHasPaidSplits(selectedEntry) || !structural) {
      payload = { description: descriptionDraft.trim() }
    } else {
      const splitsResult = buildSplitsPayload(splitModeDraft, amountDraft, entryMembers, splitStateDraft)
      if (!splitsResult.ok) {
        setMoneyError(splitsResult.error)
        addToast('error', splitsResult.error)
        return
      }
      setMoneyError(null)
      payload = {
        description: descriptionDraft.trim(),
        total_amount: parsedAmount.ok ? parsedAmount.text : undefined,
        split_type: splitsResult.split_type,
        paid_by: paidByDraft,
        ...(participantsChanged ? { splits: splitsResult.splits } : {}),
      }
    }

    setIsSavingEntry(true)
    try {
      await updateEntry(selectedEntryRef.groupId, selectedEntryRef.entryId, payload)
      addToast('success', 'Expense updated')
      await loadHistory()
      closeEntryModal(true)
    } catch (error) {
      const detail = getBalanceChangeDetail(error)
      if (detail) {
        const lines = detail.changes
          .map((change) => `${change.display_name}: ${change.before} → ${change.after}`)
          .join('\n')
        setIsSavingEntry(false)
        const confirmed = await requestConfirm({
          title: 'This changes balances',
          message: `${detail.message}\n\n${lines}`,
          confirmLabel: 'Save anyway',
        })
        if (confirmed) {
          await saveEntryWithConfirmation(payload)
        }
        return
      }
      addToast('error', getErrorMessage(error, 'Unable to update expense'))
    } finally {
      setIsSavingEntry(false)
    }
  }

  async function saveEntryWithConfirmation(payload: unknown) {
    if (!selectedEntryRef) return
    setIsSavingEntry(true)
    try {
      await updateEntry(selectedEntryRef.groupId, selectedEntryRef.entryId, payload, true)
      addToast('success', 'Expense updated')
      await loadHistory()
      closeEntryModal(true)
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to update expense'))
    } finally {
      setIsSavingEntry(false)
    }
  }

  async function onDeleteSelectedEntry() {
    if (!selectedEntryRef) {
      return
    }
    const confirmed = await requestConfirm({
      title: 'Delete expense?',
      message: 'Delete this expense? This cannot be undone.',
      confirmLabel: 'Delete expense',
    })
    if (!confirmed) {
      return
    }

    await deleteEntryFlow()
  }

  async function deleteEntryFlow(confirmBalanceChange = false) {
    if (!selectedEntryRef) return
    setIsDeletingEntry(true)
    try {
      await deleteEntry(selectedEntryRef.groupId, selectedEntryRef.entryId, confirmBalanceChange)
      addToast('success', 'Expense deleted')
      closeEntryModal(true)
      await loadHistory()
    } catch (error) {
      const detail = getBalanceChangeDetail(error)
      if (detail) {
        setIsDeletingEntry(false)
        const lines = detail.changes
          .map((change) => `${change.display_name}: ${change.before} → ${change.after}`)
          .join('\n')
        const confirmed = await requestConfirm({
          title: 'This changes balances',
          message: `${detail.message}\n\n${lines}`,
          confirmLabel: 'Delete anyway',
        })
        if (confirmed) {
          await deleteEntryFlow(true)
        }
        return
      }
      addToast('error', getErrorMessage(error, 'Unable to delete expense'))
    } finally {
      setIsDeletingEntry(false)
    }
  }

  async function onMarkEntryPaid() {
    if (!selectedEntryRef) return
    const payerName = entryMembers.find((m) => m.user_id === selectedEntry?.created_by)?.display_name ?? 'them'
    const recorded = Number(markPaidAmount ?? myShareAmount ?? 0)
    const share = Number(myShareAmount ?? 0)
    let message = `Record that you paid ${payerName} ${formatCurrency(recorded)} for ${selectedEntry?.description ?? 'this expense'}?`
    if (share > recorded) {
      message = `Your share is ${formatCurrency(share)}. Based on current balances, ${formatCurrency(recorded)} will be recorded.`
    }
    const confirmed = await requestConfirm({
      title: 'Mark as paid?',
      message,
      confirmLabel: 'Mark as paid',
    })
    if (!confirmed) return
    setIsMarkPaidLoading(true)
    try {
      const updated = await markEntryPaid(
        selectedEntryRef.groupId,
        selectedEntryRef.entryId,
        String(markPaidAmount ?? myShareAmount ?? ''),
      )
      setSelectedEntry(updated)
      addToast('success', 'Marked as paid')
      await loadHistory()
      onBalancesChanged?.()
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to mark as paid'))
    } finally {
      setIsMarkPaidLoading(false)
    }
  }

  async function onUnmarkEntryPaid() {
    if (!selectedEntryRef) return
    const confirmed = await requestConfirm({
      title: 'Undo paid?',
      message: 'Remove the paid record for your share on this expense?',
      confirmLabel: 'Undo paid',
    })
    if (!confirmed) return
    setIsMarkPaidLoading(true)
    try {
      const updated = await unmarkEntryPaid(selectedEntryRef.groupId, selectedEntryRef.entryId)
      setSelectedEntry(updated)
      addToast('success', 'Payment record removed')
      await loadHistory()
      onBalancesChanged?.()
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to undo paid'))
    } finally {
      setIsMarkPaidLoading(false)
    }
  }

  const payerDisplayName = selectedEntry
    ? entryMembers.find((member) => member.user_id === selectedEntry.created_by)?.display_name ?? null
    : null
  const myShareAmount = selectedEntry?.my_share_amount ?? null
  const markPaidAmount = selectedEntry?.mark_paid_amount ?? null

  return {
    isEntryModalOpen,
    selectedEntry,
    entryMembers,
    isEntryLoading,
    isSavingEntry,
    isDeletingEntry,
    isMarkPaidLoading,
    canEdit,
    canMarkPaid: selectedEntry?.can_mark_paid,
    canUndoMarkPaid: selectedEntry && user
      ? selectedEntry.splits.some((split) => split.user_id === user.id && split.is_paid === true)
      : false,
    myShareAmount: selectedEntry?.my_share_amount,
    markPaidAmount: selectedEntry?.mark_paid_amount,
    payerDisplayName,
    descriptionDraft,
    amountDraft,
    splitModeDraft,
    splitStateDraft,
    paidByDraft,
    moneyError,
    setDescriptionDraft,
    setAmountDraft,
    setSplitModeDraft,
    setSplitStateDraft,
    setPaidByDraft,
    setMoneyError,
    onAmountBlur: () => {
      const parsed = parseMoneyInput(amountDraft)
      if (parsed.ok) {
        setAmountDraft(parsed.text)
      }
    },
    openEntryModal,
    closeEntryModal,
    onSaveEntry,
    onDeleteSelectedEntry,
    onMarkEntryPaid,
    onUnmarkEntryPaid,
  }
}
