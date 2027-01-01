import { useMemo, useState } from 'react'

import {
  deleteReceipt,
  getGroupMembers,
  getReceipt,
  getReceiptItems,
  markReceiptPaid,
  patchReceipt,
  unmarkReceiptPaid,
  updateReceiptItems,
} from '@/api/groups'
import { BottomSheet } from '@/components/ui/BottomSheet'
import { Button } from '@/components/ui/Button'
import { Field, microLabelClassName } from '@/components/ui/Field'
import { Input } from '@/components/ui/Input'
import { LoadingSpinner } from '@/components/ui/LoadingSpinner'
import { PlusIcon, TrashIcon, WarningIcon } from '@/components/ui/icons'
import { TypeBadge } from '@/components/ui/TypeBadge'
import { useAuth } from '@/context/AuthContext'
import { useToast } from '@/context/ToastContext'
import {
  ItemAssignControls,
  assigneesFromState,
  assignStateFor,
  type ItemAssignState,
} from '@/components/receipt/ItemAssignControls'
import { TotalGapBanner } from '@/components/receipt/TotalGapBanner'
import { assigneesFromSaved, sharesFromAssignees } from '@/lib/assignmentPayload'
import type {
  GroupHistoryEntrySplitLine,
  GroupHistoryItem,
  GroupHistoryReceiptData,
  GroupMember,
  OCRLineItem,
} from '@/types/models'
import { DEFAULT_CURRENCY, formatCurrency, isZarCurrencyText } from '@/utils/currency'
import { getBalanceChangeDetail, getErrorMessage, type BalanceChangeDetail } from '@/utils/errors'
import { allocateEqual, toCents } from '@/utils/allocation'
import { isMoneyTextValid, parseMoneyInput } from '@/utils/money'

import { formatHistoryDate, formatHistoryTime, type RequestConfirm } from './historyFormat'
import { MarkPaidButtons, SplitLineRow } from './historyShared'

export type ReceiptItemDraft = {
  key: string
  description: string
  quantity: string
  price_per_unit: string
  line_subtotal: string
  line_discount: string
  final_line_total: string
  confidence: number
  /** Members sharing this item; one = full, two or more = equal. */
  assignees: string[]
  assignState: ItemAssignState
  isManual: boolean
}

function itemDraftFromOCR(item: OCRLineItem, index: number, memberIds: string[]): ReceiptItemDraft {
  const assignees = assigneesFromSaved(item.assignments)
  const fallback = assignees.length > 0 ? assignees : [...memberIds]
  return {
    key: item.id || String(index),
    description: item.description,
    quantity: String(item.quantity ?? 1),
    price_per_unit: item.price_per_unit ?? item.amount,
    line_subtotal: item.line_subtotal ?? item.amount,
    line_discount: item.line_discount ?? '0.00',
    final_line_total: item.final_line_total ?? item.amount,
    confidence: item.confidence ?? 1,
    assignees: fallback,
    assignState: assignStateFor({ assignees: fallback }, memberIds.map((user_id) => ({ user_id }))),
    isManual: false,
  }
}

function blankReceiptItem(key: string, memberIds: string[]): ReceiptItemDraft {
  return {
    key,
    description: '',
    quantity: '1',
    price_per_unit: '0.00',
    line_subtotal: '0.00',
    line_discount: '0.00',
    final_line_total: '0.00',
    confidence: 1,
    assignees: [...memberIds],
    assignState: { mode: 'all', selected: [...memberIds] },
    isManual: true,
  }
}

function isAssignStateAll(state: ItemAssignState, memberIds: string[]): boolean {
  return (
    state.mode === 'all' ||
    (state.selected.length === memberIds.length &&
      memberIds.every((id) => state.selected.includes(id)))
  )
}

// ---------------------------------------------------------------------------
// ReceiptDetailModal
// ---------------------------------------------------------------------------

export function ReceiptDetailModal({
  isOpen,
  nickname,
  merchantName,
  totalAmount,
  currency,
  paidBy,
  items,
  members,
  isLoading,
  isSaving,
  isDeleting,
  onClose,
  onNicknameChange,
  onMerchantNameChange,
  onTotalAmountChange,
  onTotalAmountBlur,
  onCurrencyChange,
  onPaidByChange,
  onItemChange,
  onItemAssignChange,
  onItemDelete,
  onItemAdd,
  onSave,
  onDelete,
  receiptSplits,
  canMarkPaid,
  canUndoMarkPaid,
  hasPaidSplits,
  isMarkPaidLoading,
  onMarkPaid,
  onUnmarkPaid,
  historyItem,
  currentUserId,
}: {
  isOpen: boolean
  nickname: string
  merchantName: string
  totalAmount: string
  currency: string
  paidBy: string
  items: ReceiptItemDraft[]
  members: GroupMember[]
  isLoading: boolean
  isSaving: boolean
  isDeleting: boolean
  onClose: () => void
  onNicknameChange: (v: string) => void
  onMerchantNameChange: (v: string) => void
  onTotalAmountChange: (v: string) => void
  onTotalAmountBlur: () => void
  onCurrencyChange: (v: string) => void
  onPaidByChange: (v: string) => void
  onItemChange: (key: string, patch: Partial<ReceiptItemDraft>) => void
  onItemAssignChange: (key: string, next: ItemAssignState) => void
  onItemDelete: (key: string) => void
  onItemAdd: () => void
  onSave: () => void
  onDelete: () => void
  receiptSplits?: GroupHistoryEntrySplitLine[]
  canMarkPaid?: boolean
  canUndoMarkPaid?: boolean
  markPaidAmount?: string | null
  myShareAmount?: string | null
  hasPaidSplits?: boolean
  isMarkPaidLoading?: boolean
  onMarkPaid?: () => void
  onUnmarkPaid?: () => void
  historyItem?: GroupHistoryItem | null
  currentUserId?: string
}) {
  const memberIds = useMemo(() => members.map((member) => member.user_id), [members])
  const itemsLocked = Boolean(hasPaidSplits)

  // Per-member share summary using the same largest-remainder rules as the backend.
  const splitSummary = useMemo(() => {
    if (members.length === 0) return null
    const shares: Record<string, number> = {}
    for (const member of members) shares[member.user_id] = 0
    for (const item of items) {
      const total = toCents(item.final_line_total) ?? 0
      const assignees = item.assignState
        ? assigneesFromState(item.assignState, memberIds)
        : item.assignees
      if (assignees.length === 0) continue
      const allocated = allocateEqual(total, assignees)
      for (const uid of assignees) {
        if (shares[uid] === undefined) continue
        shares[uid] += allocated[uid] ?? 0
      }
    }
    const owes: Record<string, number> = {}
    for (const member of members) {
      owes[member.user_id] = member.user_id === paidBy ? 0 : shares[member.user_id]
    }
    return { shares, owes }
  }, [items, members, memberIds, paidBy])

  const receiptHistory = historyItem?.type === 'receipt' ? (historyItem.data as GroupHistoryReceiptData) : null
  const paidByLabel = receiptHistory?.paid_by ?? members.find((m) => m.user_id === paidBy)?.display_name ?? ''
  const nonZar = currency.trim() !== '' && currency.trim().toUpperCase() !== 'ZAR'

  const footer = !isLoading ? (
    <div className="flex flex-wrap justify-end gap-2">
      <MarkPaidButtons
        canMarkPaid={canMarkPaid}
        canUndo={canUndoMarkPaid}
        isLoading={isMarkPaidLoading}
        onMark={() => onMarkPaid?.()}
        onUndo={() => onUnmarkPaid?.()}
      />
      <Button variant="soft-danger" onClick={onDelete} disabled={isSaving || isDeleting} size="sm">
        {isDeleting ? 'Deleting...' : 'Delete Receipt'}
      </Button>
      <Button
        variant="dark"
        onClick={onSave}
        disabled={isSaving || isDeleting || !canSaveReceipt(items)}
        size="sm"
      >
        {isSaving ? 'Saving...' : hasPaidSplits ? 'Save details' : 'Save Changes'}
      </Button>
    </div>
  ) : undefined

  return (
    <BottomSheet isOpen={isOpen} onClose={onClose} title="Receipt details" closeDisabled={isSaving || isDeleting} footer={footer}>
      {isLoading ? (
        <div className="flex justify-center py-16"><LoadingSpinner /></div>
      ) : (
        <div className="space-y-4">
          <div className="rounded-3xl border-[1.5px] border-line bg-surface-secondary/50 p-4">
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <TypeBadge kind="receipt" />
              {historyItem && (
                <span className="text-xs text-ink-tertiary">
                  {formatHistoryDate(historyItem.timestamp)} · {formatHistoryTime(historyItem.timestamp)}
                </span>
              )}
            </div>
            {paidByLabel && (
              <p className="text-sm text-ink-secondary">
                <span className="font-bold text-ink">Paid by </span>
                {paidByLabel}
              </p>
            )}
            {receiptHistory?.uploaded_by &&
              receiptHistory.paid_by &&
              receiptHistory.uploaded_by !== receiptHistory.paid_by && (
                <p className="mt-1 text-xs text-ink-tertiary">Uploaded by {receiptHistory.uploaded_by}</p>
            )}
            {receiptSplits && receiptSplits.length > 0 && (
              <ul className="mt-3 space-y-1 border-t border-line pt-3">
                {receiptSplits.map((line) => (
                  <SplitLineRow
                    key={`${line.user_id ?? line.display_name}-${line.amount}`}
                    line={line}
                    currency={currency || undefined}
                    currentUserId={currentUserId}
                  />
                ))}
              </ul>
            )}
          </div>

          {nonZar && (
            <p className="rounded-2xl border-[1.5px] border-orange-200 bg-orange-50/60 px-3 py-2 text-xs font-semibold leading-5 text-orange-700">
              This receipt is in {currency}. SplitEasy balances use ZAR — convert the amounts to rand
              and change the currency to ZAR before assigning.
            </p>
          )}

          <div className="space-y-3">
            <Field label="Nickname" htmlFor="receiptNickname">
              <Input id="receiptNickname" value={nickname} onChange={(e) => onNicknameChange(e.target.value)} placeholder="e.g. Groceries" disabled={isSaving || isDeleting} />
            </Field>
            <Field label="Merchant" htmlFor="receiptMerchant">
              <Input id="receiptMerchant" value={merchantName} onChange={(e) => onMerchantNameChange(e.target.value)} disabled={isSaving || isDeleting} />
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field
                label="Total Amount"
                htmlFor="receiptTotal"
                error={totalAmount.trim() !== '' && !isMoneyTextValid(totalAmount) ? 'Amount must have at most 2 decimal places' : undefined}
              >
                <Input
                  id="receiptTotal"
                  inputMode="decimal"
                  value={totalAmount}
                  onChange={(e) => onTotalAmountChange(e.target.value)}
                  onBlur={onTotalAmountBlur}
                  disabled={isSaving || isDeleting || hasPaidSplits}
                />
              </Field>
              <Field label="Currency" htmlFor="receiptCurrency">
                <Input id="receiptCurrency" value={currency} onChange={(e) => onCurrencyChange(e.target.value)} maxLength={6} disabled={isSaving || isDeleting} />
              </Field>
            </div>
            <Field label="Paid by" htmlFor="receiptPaidBy">
              <select
                id="receiptPaidBy"
                value={paidBy}
                onChange={(e) => onPaidByChange(e.target.value)}
                disabled={isSaving || isDeleting || hasPaidSplits}
                className="h-12 w-full rounded-2xl border-[1.5px] border-field-border bg-field px-4 text-base text-ink outline-none transition-all duration-200 focus:border-pastel-purple focus:bg-white focus:ring-4 focus:ring-pastel-lavender/35 disabled:opacity-60"
              >
                {members.map((m) => (
                  <option key={m.user_id} value={m.user_id}>{m.display_name}</option>
                ))}
              </select>
            </Field>
          </div>

          <div className="space-y-3">
            <TotalGapBanner items={items} totalAmount={totalAmount} currency={currency || 'ZAR'} />
            <h4 className={microLabelClassName}>Line Items</h4>
            {items.map((item) => {
              const uncertain = item.confidence > 0 && item.confidence < 0.85
              return (
                <div
                  key={item.key}
                  className={`space-y-3 rounded-[20px] border-[1.5px] p-3 ${uncertain ? 'border-orange-200 bg-orange-50/60' : 'border-line bg-white'}`}
                >
                  <div className="flex items-start gap-2">
                    <div className="min-w-0 flex-1">
                      <Input
                        placeholder="Description"
                        value={item.description}
                        onChange={(e) => onItemChange(item.key, { description: e.target.value })}
                        disabled={itemsLocked || isSaving || isDeleting}
                      />
                    </div>
                    {uncertain && (
                      <span className="flex shrink-0 items-center gap-1 text-[10px] font-bold text-orange-600">
                        <WarningIcon className="h-4 w-4" />
                        Uncertain
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => onItemDelete(item.key)}
                      disabled={itemsLocked || isSaving || isDeleting}
                      aria-label="Delete line item"
                      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl text-ink-tertiary transition hover:bg-surface-secondary hover:text-ink disabled:opacity-40"
                    >
                      <TrashIcon className="h-4 w-4" />
                    </button>
                  </div>

                  <div className="grid grid-cols-3 gap-2">
                    <Field label="Qty">
                      <Input inputMode="numeric" value={item.quantity} onChange={(e) => onItemChange(item.key, { quantity: e.target.value })} disabled={itemsLocked || isSaving || isDeleting} />
                    </Field>
                    <Field label="Price/unit">
                      <Input inputMode="decimal" value={item.price_per_unit} onChange={(e) => onItemChange(item.key, { price_per_unit: e.target.value })} disabled={itemsLocked || isSaving || isDeleting} />
                    </Field>
                    <Field label="Pre-Discount">
                      <Input inputMode="decimal" value={item.line_subtotal} onChange={(e) => onItemChange(item.key, { line_subtotal: e.target.value })} disabled={itemsLocked || isSaving || isDeleting} readOnly={item.isManual} className={item.isManual ? 'bg-surface-secondary text-ink-tertiary' : ''} />
                    </Field>
                    <Field label="Discount">
                      <Input inputMode="decimal" value={item.line_discount} onChange={(e) => onItemChange(item.key, { line_discount: e.target.value })} disabled={itemsLocked || isSaving || isDeleting} />
                    </Field>
                    <Field label="After Discount" className="col-span-2">
                      <Input inputMode="decimal" value={item.final_line_total} onChange={(e) => onItemChange(item.key, { final_line_total: e.target.value })} disabled={itemsLocked || isSaving || isDeleting} readOnly={item.isManual} className={item.isManual ? 'bg-surface-secondary text-ink-tertiary' : ''} />
                    </Field>
                  </div>

                  <Field
                    label="Assign to"
                    error={
                      item.assignState.mode === 'custom' && item.assignState.selected.length === 0
                        ? 'Choose at least one person'
                        : undefined
                    }
                  >
                    <ItemAssignControls
                      value={item.assignState}
                      members={members}
                      disabled={itemsLocked || isSaving || isDeleting}
                      onChange={(next) => onItemAssignChange(item.key, next)}
                    />
                  </Field>
                </div>
              )
            })}

            <button
              type="button"
              onClick={onItemAdd}
              disabled={itemsLocked || isSaving || isDeleting}
              className="flex w-full items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-line py-3 text-sm font-bold text-ink-tertiary transition hover:border-violet-200 hover:text-ink-secondary disabled:opacity-40"
            >
              <PlusIcon className="h-4 w-4" />
              Add item
            </button>
          </div>

          {splitSummary && (
            <div className="rounded-2xl bg-surface-secondary p-3 text-sm text-ink-secondary">
              <p className="mb-1 text-[10px] font-bold uppercase tracking-wide text-ink-tertiary">Split Summary</p>
              <p className="mb-1 text-[10px] font-bold uppercase tracking-wide text-ink-tertiary">Owes</p>
              {members.map((member) => (
                <div key={member.user_id} className="flex justify-between">
                  <span>{member.display_name} owes</span>
                  <span className="font-semibold tabular-nums text-ink">
                    {formatCurrency((splitSummary.owes[member.user_id] ?? 0) / 100, currency || DEFAULT_CURRENCY)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </BottomSheet>
  )
}

function canSaveReceipt(items: ReceiptItemDraft[]): boolean {
  if (items.length === 0) return false
  const moneyOk = items.every(
    (item) =>
      isMoneyTextValid(item.final_line_total) &&
      isMoneyTextValid(item.price_per_unit) &&
      isMoneyTextValid(item.line_discount),
  )
  if (!moneyOk) return false
  return items.every((item) => item.assignState.selected.length > 0)
}


// ---------------------------------------------------------------------------
// useReceiptDetailModal
// ---------------------------------------------------------------------------

export function useReceiptDetailModal(
  loadHistory: () => Promise<void>,
  requestConfirm: RequestConfirm,
  onBalancesChanged?: () => void,
) {
  const { addToast } = useToast()
  const { user } = useAuth()
  const [isOpen, setIsOpen] = useState(false)
  const [receiptId, setReceiptId] = useState('')
  const [groupId, setGroupId] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [isDeleting, setIsDeleting] = useState(false)
  const [isMarkPaidLoading, setIsMarkPaidLoading] = useState(false)
  const [members, setMembers] = useState<GroupMember[]>([])
  const [items, setItems] = useState<ReceiptItemDraft[]>([])
  const [nickname, setNickname] = useState('')
  const [merchantName, setMerchantName] = useState('')
  const [totalAmount, setTotalAmount] = useState('')
  const [currency, setCurrency] = useState('')
  const [paidBy, setPaidBy] = useState('')
  const [nextItemKey, setNextItemKey] = useState(0)
  const [canMarkPaid, setCanMarkPaid] = useState(false)
  const [myShareAmount, setMyShareAmount] = useState<string | null>(null)
  const [markPaidAmount, setMarkPaidAmount] = useState<string | null>(null)
  const [receiptSplits, setReceiptSplits] = useState<GroupHistoryEntrySplitLine[]>([])
  const [payerDisplayName, setPayerDisplayName] = useState<string | null>(null)
  /** Snapshot of the loaded state, used to detect metadata-only edits. */
  const [initialItems, setInitialItems] = useState<ReceiptItemDraft[]>([])
  const [initialPaidBy, setInitialPaidBy] = useState('')
  const [initialCurrency, setInitialCurrency] = useState('')
  const [initialStatus, setInitialStatus] = useState('')

  async function openReceiptModal(item: GroupHistoryItem) {
    if (item.type !== 'receipt') return
    const data = item.data as GroupHistoryReceiptData
    setIsOpen(true)
    setIsLoading(true)
    setReceiptId(item.id)
    setGroupId(item.group_id)
    setNickname(data.nickname ?? '')
    setMerchantName(data.merchant_name ?? '')
    setTotalAmount(data.total_amount ?? '')
    setCurrency(data.currency ?? 'ZAR')
    setCanMarkPaid(Boolean(data.can_mark_paid))
    setMyShareAmount(data.my_share_amount ?? null)
    setMarkPaidAmount(data.mark_paid_amount ?? null)
    setReceiptSplits(data.splits ?? [])
    setPayerDisplayName(data.paid_by ?? null)
    setInitialCurrency(data.currency ?? 'ZAR')
    setInitialStatus((data.status as string) ?? '')

    try {
      const [ocrItems, groupMembers, receiptResponse] = await Promise.all([
        getReceiptItems(item.id),
        getGroupMembers(item.group_id),
        getReceipt(item.id),
      ])
      const memberIds = groupMembers.map((member) => member.user_id)
      const drafts = ocrItems.map((it, i) => itemDraftFromOCR(it, i, memberIds))
      setItems(drafts)
      setInitialItems(drafts)
      setNextItemKey(ocrItems.length)
      setMembers(groupMembers)
      // Fall back to the uploader, exactly as the balances service does.
      const storedPaidBy =
        (data.paid_by_user_id as string | null | undefined) ?? receiptResponse.uploaded_by
      if (storedPaidBy) {
        setPaidBy(storedPaidBy)
      }
      setInitialPaidBy(storedPaidBy ?? '')
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to load receipt details'))
    } finally {
      setIsLoading(false)
    }
  }

  function closeReceiptModal(force = false) {
    if (!force && (isSaving || isDeleting)) return
    setIsOpen(false)
    setReceiptId('')
    setGroupId('')
    setItems([])
    setMembers([])
    setCanMarkPaid(false)
    setMyShareAmount(null)
    setMarkPaidAmount(null)
    setReceiptSplits([])
    setPayerDisplayName(null)
  }

  function onItemChange(key: string, patch: Partial<ReceiptItemDraft>) {
    setItems((prev) =>
      prev.map((it) => {
        if (it.key !== key) return it
        const next = { ...it, ...patch }
        if (next.isManual) {
          const qty = parseFloat(next.quantity) || 0
          const ppu = parseFloat(next.price_per_unit) || 0
          const disc = parseFloat(next.line_discount) || 0
          const sub = qty * ppu
          next.line_subtotal = sub.toFixed(2)
          next.final_line_total = (sub - disc).toFixed(2)
        }
        return next
      }),
    )
  }

  function onItemAssignChange(key: string, next: ItemAssignState) {
    setItems((prev) =>
      prev.map((it) =>
        it.key === key
          ? { ...it, assignState: next, assignees: assigneesFromState(next, members.map((m) => m.user_id)) }
          : it,
      ),
    )
  }

  function onItemDelete(key: string) {
    setItems((prev) => prev.filter((it) => it.key !== key))
  }

  function onItemAdd() {
    const key = String(nextItemKey)
    setNextItemKey((k) => k + 1)
    setItems((prev) => [
      ...prev,
      blankReceiptItem(key, members.map((member) => member.user_id)),
    ])
  }

  function onTotalAmountBlur() {
    const parsed = parseMoneyInput(totalAmount)
    if (parsed.ok) {
      setTotalAmount(parsed.text)
    }
  }

  type StructuralDiff = {
    changed: boolean
    itemsEdited: boolean
    payerOrAssigneesChanged: boolean
    currencyChanged: boolean
  }

  function structuralDiff(
    drafts: ReceiptItemDraft[],
    originals: ReceiptItemDraft[],
    newPaidBy: string,
    originalPaidBy: string,
    newCurrency: string,
    originalCurrency: string,
  ): StructuralDiff {
    const result: StructuralDiff = {
      changed: false,
      itemsEdited: false,
      payerOrAssigneesChanged: false,
      currencyChanged: false,
    }
    const memberIds = members.map((member) => member.user_id)
    if (drafts.length !== originals.length) {
      result.changed = true
      result.itemsEdited = true
    }
    const originalByKey = new Map(originals.map((item) => [item.key, item]))
    for (const draft of drafts) {
      const original = originalByKey.get(draft.key)
      if (!original) {
        result.changed = true
        result.itemsEdited = true
        continue
      }
      const itemFieldsChanged =
        draft.description !== original.description ||
        draft.final_line_total !== original.final_line_total ||
        draft.quantity !== original.quantity ||
        draft.price_per_unit !== original.price_per_unit ||
        draft.line_subtotal !== original.line_subtotal ||
        draft.line_discount !== original.line_discount
      const draftAll = isAssignStateAll(draft.assignState, memberIds)
      const originalAll = isAssignStateAll(original.assignState, memberIds)
      const draftAssignees = assigneesFromState(draft.assignState, memberIds)
      const originalAssignees = assigneesFromState(original.assignState, memberIds)
      const assigneesChanged =
        draftAll !== originalAll || draftAssignees.join('|') !== originalAssignees.join('|')
      if (itemFieldsChanged) {
        result.changed = true
        result.itemsEdited = true
      }
      if (assigneesChanged) {
        result.changed = true
        result.payerOrAssigneesChanged = true
      }
    }
    if (newPaidBy !== originalPaidBy) {
      result.changed = true
      result.payerOrAssigneesChanged = true
    }
    if (newCurrency !== originalCurrency) {
      result.changed = true
      result.currencyChanged = true
    }
    return result
  }

  async function onSave() {
    if (!receiptId) return
    const memberIds = members.map((member) => member.user_id)
    if (items.length === 0) {
      addToast('error', 'Add at least one line item')
      return
    }
    for (const item of items) {
      if (item.assignState.mode === 'custom' && item.assignState.selected.length === 0) {
        addToast('error', 'Choose at least one person for every item')
        return
      }
      if (!isMoneyTextValid(item.final_line_total) || !isMoneyTextValid(item.price_per_unit)) {
        addToast('error', 'Amounts must have at most 2 decimal places')
        return
      }
    }
    const parsedTotal = parseMoneyInput(totalAmount)
    if (!parsedTotal.ok && totalAmount.trim() !== '') {
      addToast('error', parsedTotal.error)
      return
    }
    if (!paidBy) {
      addToast('error', 'Select who paid')
      return
    }
    const isAssignedAtLoad = initialStatus === 'assigned'
    const diff = structuralDiff(
      items,
      initialItems,
      paidBy,
      initialPaidBy,
      currency,
      initialCurrency,
    )
    const stillForeign = !isZarCurrencyText(currency)
    // A confirmed (not-yet-assigned) receipt must always be saved through the
    // atomic assignment endpoint, even when nothing else changed — unless it is
    // still in a foreign currency, which cannot be assigned.
    const hasStructure = !isAssignedAtLoad || diff.changed
    // Converting a foreign receipt to rand must be confirmed before it counts
    // its amounts as rand.
    const convertsToZar =
      !isZarCurrencyText(initialCurrency) && isZarCurrencyText(currency) && initialCurrency.trim() !== ''
    if (convertsToZar) {
      setIsSaving(false)
      const confirmed = await requestConfirm({
        title: 'Convert to rand?',
        message:
          'This receipt is currently in another currency. Changing the currency to ZAR counts its total and line items as rand. Confirm that you have converted the amounts to rand first.',
        confirmLabel: 'Converted to rand',
      })
      if (!confirmed) return
    }
    const patchOptions = convertsToZar ? { confirmCurrencyConversion: true } : undefined
    const buildItemsPayload = (withAssignments: boolean) => ({
      ...(withAssignments ? { paid_by: paidBy } : {}),
      ...(convertsToZar && withAssignments
        ? { currency, confirm_currency_conversion: true }
        : {}),
      items: items.map((item) => {
        const assignees = assigneesFromState(item.assignState, memberIds)
        return {
          description: item.description || 'Item',
          amount: (parseFloat(item.final_line_total) || 0).toFixed(2),
          quantity: parseInt(item.quantity) || 1,
          price_per_unit: item.price_per_unit || null,
          line_subtotal: item.line_subtotal || null,
          line_discount: item.line_discount || '0.00',
          final_line_total: item.final_line_total || null,
          ...(withAssignments ? { shares: sharesFromAssignees(assignees) } : {}),
        }
      }),
    })
    const buildReceiptPayload = (includeCurrency: boolean) => ({
      nickname: nickname || null,
      merchant_name: merchantName || null,
      total_amount:
        hasPaidSplits || totalAmount.trim() === '' ? undefined : parsedTotal.ok ? parsedTotal.text : undefined,
      ...(includeCurrency ? { currency: currency || null } : {}),
    })
    setIsSaving(true)
    try {
      if (hasPaidSplits) {
        // Paid splits lock the items; metadata-only edits are still allowed.
        await patchReceipt(receiptId, buildReceiptPayload(true), patchOptions)
      } else if (convertsToZar) {
        if (diff.changed || isAssignedAtLoad) {
          // One atomic request converts the currency and saves the items and
          // assignments together, so no state exists where the stored foreign
          // amounts count as rand.
          try {
            await updateReceiptItems(receiptId, buildItemsPayload(true))
          } catch (saveError) {
            const detail = getBalanceChangeDetail(saveError)
            if (!detail) throw saveError
            setIsSaving(false)
            await confirmAndRetryAssignment(buildItemsPayload(true), detail)
            return
          }
          await patchReceipt(receiptId, buildReceiptPayload(false))
        } else {
          // Conversion-only save of an unassigned receipt: it stays awaiting
          // assignment.
          await patchReceipt(receiptId, buildReceiptPayload(true), patchOptions)
        }
      } else if (stillForeign) {
        if (diff.payerOrAssigneesChanged && !diff.itemsEdited) {
          setIsSaving(false)
          addToast(
            'error',
            'Assignments and the payer can only be saved once this receipt is in ZAR. Convert the amounts to rand and set the currency to ZAR first.',
          )
          return
        }
        if (diff.itemsEdited) {
          // Item edits are saved without assignments; a foreign receipt cannot
          // hold assignments.
          try {
            await updateReceiptItems(receiptId, buildItemsPayload(false))
          } catch (saveError) {
            const detail = getBalanceChangeDetail(saveError)
            if (!detail) throw saveError
            setIsSaving(false)
            await confirmAndRetryAssignment(buildItemsPayload(false), detail)
            return
          }
        }
        await patchReceipt(receiptId, buildReceiptPayload(true))
        if (diff.payerOrAssigneesChanged) {
          addToast(
            'info',
            'Item changes saved. Assignments and the payer were not changed — convert the receipt to ZAR first.',
          )
        }
      } else if (hasStructure) {
        // Atomic save: items and assignments in one request, receipt stays assigned.
        const itemsPayload = buildItemsPayload(true)
        try {
          await updateReceiptItems(receiptId, itemsPayload)
          await patchReceipt(receiptId, buildReceiptPayload(true))
        } catch (saveError) {
          const detail = getBalanceChangeDetail(saveError)
          if (!detail) throw saveError
          setIsSaving(false)
          await confirmAndSaveStructure(itemsPayload, buildReceiptPayload(true), detail)
          return
        }
      } else {
        // Metadata-only edit: never touch items or assignments.
        await patchReceipt(receiptId, buildReceiptPayload(true))
      }
      addToast('success', 'Receipt updated')
      await loadHistory()
      closeReceiptModal(true)
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to save receipt'))
    } finally {
      setIsSaving(false)
    }
  }

  async function confirmAndRetryAssignment(
    itemsPayload: unknown,
    detail: BalanceChangeDetail,
  ) {
    const lines = detail.changes
      .map((change) => `${change.display_name}: ${change.before} → ${change.after}`)
      .join('\n')
    const confirmed = await requestConfirm({
      title: 'This changes balances',
      message: `${detail.message}\n\n${lines}`,
      confirmLabel: 'Save anyway',
    })
    if (!confirmed) return
    setIsSaving(true)
    try {
      await updateReceiptItems(receiptId, itemsPayload, true)
      addToast('success', 'Receipt updated')
      await loadHistory()
      closeReceiptModal(true)
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to save receipt'))
    } finally {
      setIsSaving(false)
    }
  }

  async function confirmAndSaveStructure(
    itemsPayload: unknown,
    receiptPayload: unknown,
    detail: BalanceChangeDetail,
  ) {
    const lines = detail.changes
      .map((change) => `${change.display_name}: ${change.before} → ${change.after}`)
      .join('\n')
    const confirmed = await requestConfirm({
      title: 'This changes balances',
      message: `${detail.message}\n\n${lines}`,
      confirmLabel: 'Save anyway',
    })
    if (!confirmed) return
    setIsSaving(true)
    try {
      await updateReceiptItems(receiptId, itemsPayload, true)
      await patchReceipt(receiptId, receiptPayload, { confirmBalanceChange: true, confirmCurrencyConversion: true })
      addToast('success', 'Receipt updated')
      await loadHistory()
      closeReceiptModal(true)
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to save receipt'))
    } finally {
      setIsSaving(false)
    }
  }

  async function onDelete() {
    if (!receiptId) return
    const confirmed = await requestConfirm({
      title: 'Delete receipt?',
      message: 'Delete this receipt? This cannot be undone.',
      confirmLabel: 'Delete receipt',
    })
    if (!confirmed) return
    await deleteWithConfirmation()
  }

  async function deleteWithConfirmation(confirmBalanceChange = false) {
    setIsDeleting(true)
    try {
      await deleteReceipt(receiptId, confirmBalanceChange)
      addToast('success', 'Receipt deleted')
      closeReceiptModal(true)
      await loadHistory()
    } catch (error) {
      const detail = getBalanceChangeDetail(error)
      if (detail) {
        setIsDeleting(false)
        const lines = detail.changes
          .map((change) => `${change.display_name}: ${change.before} → ${change.after}`)
          .join('\n')
        const confirmed = await requestConfirm({
          title: 'This changes balances',
          message: `${detail.message}\n\n${lines}`,
          confirmLabel: 'Delete anyway',
        })
        if (confirmed) {
          await deleteWithConfirmation(true)
        }
        return
      }
      addToast('error', getErrorMessage(error, 'Unable to delete receipt'))
    } finally {
      setIsDeleting(false)
    }
  }

  async function onMarkReceiptPaid() {
    if (!groupId || !receiptId) return
    const recorded = Number(markPaidAmount ?? myShareAmount ?? 0)
    const share = Number(myShareAmount ?? 0)
    let message = `Record that you paid ${payerDisplayName ?? 'them'} ${formatCurrency(recorded, currency || undefined)} for ${nickname || merchantName || 'this receipt'}?`
    if (share > recorded) {
      message = `Your share is ${formatCurrency(share, currency || undefined)}. Based on current balances, ${formatCurrency(recorded, currency || undefined)} will be recorded.`
    }
    const confirmed = await requestConfirm({
      title: 'Mark as paid?',
      message,
      confirmLabel: 'Mark as paid',
    })
    if (!confirmed) return
    setIsMarkPaidLoading(true)
    try {
      const updated = await markReceiptPaid(groupId, receiptId, String(markPaidAmount ?? myShareAmount ?? ''))
      setCanMarkPaid(Boolean(updated.can_mark_paid))
      setMyShareAmount(updated.my_share_amount ?? null)
      setMarkPaidAmount(updated.mark_paid_amount ?? null)
      setReceiptSplits(updated.splits.map((line) => ({
        user_id: line.user_id,
        display_name: line.display_name,
        amount: line.amount,
        is_paid: line.is_paid,
        paid_at: line.paid_at,
      })))
      addToast('success', 'Marked as paid')
      await loadHistory()
      onBalancesChanged?.()
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to mark as paid'))
    } finally {
      setIsMarkPaidLoading(false)
    }
  }

  async function onUnmarkReceiptPaid() {
    if (!groupId || !receiptId) return
    const confirmed = await requestConfirm({
      title: 'Undo paid?',
      message: 'Remove the paid record for your share on this receipt?',
      confirmLabel: 'Undo paid',
    })
    if (!confirmed) return
    setIsMarkPaidLoading(true)
    try {
      const updated = await unmarkReceiptPaid(groupId, receiptId)
      setCanMarkPaid(Boolean(updated.can_mark_paid))
      setMyShareAmount(updated.my_share_amount ?? null)
      setMarkPaidAmount(updated.mark_paid_amount ?? null)
      setReceiptSplits(updated.splits.map((line) => ({
        user_id: line.user_id,
        display_name: line.display_name,
        amount: line.amount,
        is_paid: line.is_paid,
        paid_at: line.paid_at,
      })))
      addToast('success', 'Payment record removed')
      await loadHistory()
      onBalancesChanged?.()
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to undo paid'))
    } finally {
      setIsMarkPaidLoading(false)
    }
  }

  const canUndoMarkPaid = user
    ? receiptSplits.some((split) => split.user_id === user.id && split.is_paid === true)
    : false
  const hasPaidSplits = receiptSplits.some((split) => split.is_paid === true)

  return {
    isOpen,
    receiptId,
    groupId,
    isLoading,
    isSaving,
    isDeleting,
    isMarkPaidLoading,
    members,
    items,
    nickname,
    merchantName,
    totalAmount,
    currency,
    paidBy,
    receiptSplits,
    canMarkPaid,
    canUndoMarkPaid,
    myShareAmount,
    markPaidAmount,
    payerDisplayName,
    hasPaidSplits,
    nextItemKey,
    setNickname,
    setMerchantName,
    setTotalAmount,
    setCurrency,
    setPaidBy,
    openReceiptModal,
    closeReceiptModal,
    onItemChange,
    onItemAssignChange,
    onItemDelete,
    onItemAdd,
    onTotalAmountBlur,
    onSave,
    onDelete,
    onMarkReceiptPaid,
    onUnmarkReceiptPaid,
  }
}
