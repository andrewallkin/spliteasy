import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { getHistory } from '@/api/groups'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { FilterChips } from '@/components/ui/FilterChips'
import { ClockIcon } from '@/components/ui/icons'
import { PageContent, PageHeader } from '@/components/ui/PageHeader'
import { Skeleton } from '@/components/ui/Skeleton'
import { useAuth } from '@/context/AuthContext'
import { useToast } from '@/context/ToastContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { groupTheme } from '@/lib/theme'
import type { GroupHistoryItem, Receipt } from '@/types/models'
import { getErrorMessage } from '@/utils/errors'

import { EntryDetailModal, useExpenseEntryModal } from './EntryDetailSheet'
import { HistoryCard } from './HistoryCard'
import {
  calendarDayKey,
  dayLabel,
  formatHistoryDate,
  formatHistoryTime,
  historyFilterLabels,
  historyFilters,
  toSplitMode,
  type SplitMode,
} from './historyFormat'
import { ReceiptDetailModal, useReceiptDetailModal } from './ReceiptDetailSheet'
import { ReceiptImageModal } from './ReceiptImageViewer'

export {
  formatHistoryDate,
  formatHistoryTime,
  historyFilterLabels,
  historyFilters,
  toSplitMode,
  type SplitMode,
}
export { HistoryCard } from './HistoryCard'
export { ReceiptImageModal } from './ReceiptImageViewer'
export { ReceiptDetailModal, useReceiptDetailModal } from './ReceiptDetailSheet'
export { EntryDetailModal, useExpenseEntryModal } from './EntryDetailSheet'

type GroupScopedHistoryProps = {
  groupId: string
  variant: 'page' | 'embedded'
  onBalancesChanged?: () => void
  /** Receipts with confirmed status that are waiting to be assigned. */
  awaitingReceipts?: Receipt[]
  onReceiptsChanged?: () => void
}

export function GroupScopedHistory({
  groupId,
  variant,
  onBalancesChanged,
  awaitingReceipts,
  onReceiptsChanged,
}: GroupScopedHistoryProps) {
  const [filter, setFilter] = useState<(typeof historyFilters)[number]>('all')
  const [items, setItems] = useState<GroupHistoryItem[]>([])
  const [imageModal, setImageModal] = useState<{
    receiptId: string
    imageCount: number
    imageUrls?: string[]
  } | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [detailHistoryItem, setDetailHistoryItem] = useState<GroupHistoryItem | null>(null)
  const { user } = useAuth()
  const { addToast } = useToast()
  const deleteConfirm = useConfirmDialog()

  const loadHistory = useCallback(async () => {
    setIsLoading(true)
    try {
      setItems(await getHistory(groupId, filter === 'all' ? undefined : filter))
    } catch (error) {
      addToast('error', getErrorMessage(error, 'Unable to load history'))
    } finally {
      setIsLoading(false)
    }
  }, [groupId, filter, addToast])

  useEffect(() => {
    void loadHistory()
  }, [loadHistory])

  // Only edits notify the parent. Doing it from loadHistory would loop: the parent
  // re-renders, passes a new callback, and the effect above loads history again.
  async function reloadAfterReceiptChange() {
    await loadHistory()
    onReceiptsChanged?.()
  }

  const entryModal = useExpenseEntryModal(loadHistory, deleteConfirm.confirm, onBalancesChanged)
  const receiptModal = useReceiptDetailModal(reloadAfterReceiptChange, deleteConfirm.confirm, onBalancesChanged)

  const filterOptions = useMemo(
    () => historyFilters.map((value) => ({ value, label: historyFilterLabels[value] })),
    [],
  )
  const rememberedNamesByGroupRef = useRef<Record<string, string>>({})
  const nameFromItems = items.find((item) => item.group_name)?.group_name
  if (nameFromItems) {
    rememberedNamesByGroupRef.current[groupId] = nameFromItems
  }
  const groupPageSubtitle = rememberedNamesByGroupRef.current[groupId] || 'All transactions in this group'

  const listBody = (
    <>
      {(awaitingReceipts?.length ?? 0) > 0 && (
        <div className="space-y-2 rounded-3xl border-[1.5px] border-amber-200 bg-amber-50/70 p-4">
          <p className="text-sm font-semibold text-amber-800">
            {awaitingReceipts!.length} receipt{awaitingReceipts!.length > 1 ? 's' : ''} awaiting assignment
          </p>
          <div className="space-y-1.5">
            {awaitingReceipts!.map((receipt) => (
              <div
                key={receipt.id}
                className="flex items-center justify-between gap-2 rounded-2xl bg-white/80 px-3 py-2.5"
              >
                <p className="min-w-0 truncate text-sm font-medium text-amber-900">
                  {receipt.nickname ?? receipt.merchant_name ?? 'Unnamed receipt'}
                </p>
                <button
                  type="button"
                  onClick={() => {
                    const syntheticItem: GroupHistoryItem = {
                      type: 'receipt',
                      id: receipt.id,
                      group_id: receipt.group_id,
                      group_name: '',
                      timestamp: receipt.created_at,
                      data: {
                        status: receipt.status,
                        nickname: receipt.nickname,
                        merchant_name: receipt.merchant_name,
                        total_amount: receipt.total_amount,
                        currency: receipt.currency,
                        paid_by_user_id: receipt.paid_by_user_id,
                        can_mark_paid: false,
                        splits: [],
                      },
                    }
                    setDetailHistoryItem(syntheticItem)
                    void receiptModal.openReceiptModal(syntheticItem)
                  }}
                  className="shrink-0 rounded-xl bg-amber-500 px-3 py-1.5 text-xs font-extrabold text-white transition hover:bg-amber-600"
                >
                  Assign
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      <FilterChips value={filter} onChange={setFilter} options={filterOptions} aria-label="Filter transactions" />

      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 4 }, (_, index) => (
            <Skeleton key={index} className="h-[72px] rounded-3xl" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          icon={<ClockIcon className="h-7 w-7" />}
          title="No history yet"
          description="Transactions will appear here."
        />
      ) : (
        <div className="space-y-3">
          {items.map((item, index) => {
            const showDayLabel = index === 0 || calendarDayKey(item.timestamp) !== calendarDayKey(items[index - 1].timestamp)
            return (
              <Fragment key={`${item.group_id}-${item.type}-${item.id}`}>
                {showDayLabel && (
                  <p className="pt-1 text-[11px] font-extrabold uppercase tracking-wider text-ink-tertiary">
                    {dayLabel(item.timestamp)}
                  </p>
                )}
                <HistoryCard
                  item={item}
                  showGroupName={false}
                  onEntryClick={(historyItem) => {
                    setDetailHistoryItem(historyItem)
                    entryModal.openEntryModal(historyItem)
                  }}
                  onReceiptClick={(historyItem) => {
                    setDetailHistoryItem(historyItem)
                    receiptModal.openReceiptModal(historyItem)
                  }}
                  onReceiptImageClick={(receiptId, imageCount, imageUrls) =>
                    setImageModal({ receiptId, imageCount, imageUrls })
                  }
                />
              </Fragment>
            )
          })}
        </div>
      )}
    </>
  )

  const modals = (
    <>
      <EntryDetailModal
        isOpen={entryModal.isEntryModalOpen}
        entry={entryModal.selectedEntry}
        members={entryModal.entryMembers}
        isLoading={entryModal.isEntryLoading}
        isSaving={entryModal.isSavingEntry}
        isDeleting={entryModal.isDeletingEntry}
        canEdit={entryModal.canEdit}
        descriptionDraft={entryModal.descriptionDraft}
        amountDraft={entryModal.amountDraft}
        splitMode={entryModal.splitModeDraft}
        splitState={entryModal.splitStateDraft}
        paidBy={entryModal.paidByDraft}
        moneyError={entryModal.moneyError}
        onClose={entryModal.closeEntryModal}
        onDescriptionChange={entryModal.setDescriptionDraft}
        onAmountChange={entryModal.setAmountDraft}
        onAmountBlur={entryModal.onAmountBlur}
        onSplitModeChange={entryModal.setSplitModeDraft}
        onSplitStateChange={entryModal.setSplitStateDraft}
        onPaidByChange={entryModal.setPaidByDraft}
        onSave={entryModal.onSaveEntry}
        onDelete={entryModal.onDeleteSelectedEntry}
        canMarkPaid={entryModal.canMarkPaid}
        canUndoMarkPaid={entryModal.canUndoMarkPaid}
        markPaidAmount={entryModal.markPaidAmount}
        myShareAmount={entryModal.myShareAmount}
        isMarkPaidLoading={entryModal.isMarkPaidLoading}
        onMarkPaid={entryModal.onMarkEntryPaid}
        onUnmarkPaid={entryModal.onUnmarkEntryPaid}
        historyItem={detailHistoryItem}
        currentUserId={user?.id}
      />

      <ReceiptDetailModal
        isOpen={receiptModal.isOpen}
        nickname={receiptModal.nickname}
        merchantName={receiptModal.merchantName}
        totalAmount={receiptModal.totalAmount}
        currency={receiptModal.currency}
        paidBy={receiptModal.paidBy}
        items={receiptModal.items}
        members={receiptModal.members}
        isLoading={receiptModal.isLoading}
        isSaving={receiptModal.isSaving}
        isDeleting={receiptModal.isDeleting}
        receiptSplits={receiptModal.receiptSplits}
        canMarkPaid={receiptModal.canMarkPaid}
        canUndoMarkPaid={receiptModal.canUndoMarkPaid}
        markPaidAmount={receiptModal.markPaidAmount}
        myShareAmount={receiptModal.myShareAmount}
        hasPaidSplits={receiptModal.hasPaidSplits}
        isMarkPaidLoading={receiptModal.isMarkPaidLoading}
        onMarkPaid={receiptModal.onMarkReceiptPaid}
        onUnmarkPaid={receiptModal.onUnmarkReceiptPaid}
        onClose={receiptModal.closeReceiptModal}
        onNicknameChange={receiptModal.setNickname}
        onMerchantNameChange={receiptModal.setMerchantName}
        onTotalAmountChange={receiptModal.setTotalAmount}
        onTotalAmountBlur={receiptModal.onTotalAmountBlur}
        onCurrencyChange={receiptModal.setCurrency}
        onPaidByChange={receiptModal.setPaidBy}
        onItemChange={receiptModal.onItemChange}
        onItemAssignChange={receiptModal.onItemAssignChange}
        onItemDelete={receiptModal.onItemDelete}
        onItemAdd={receiptModal.onItemAdd}
        onSave={receiptModal.onSave}
        onDelete={receiptModal.onDelete}
        historyItem={detailHistoryItem}
        currentUserId={user?.id}
      />
      <ReceiptImageModal
        isOpen={imageModal !== null}
        receiptId={imageModal?.receiptId ?? ''}
        imageCount={imageModal?.imageCount ?? 1}
        imageUrls={imageModal?.imageUrls}
        onClose={() => setImageModal(null)}
      />
      <ConfirmDialog
        {...deleteConfirm.dialogProps}
        isLoading={entryModal.isDeletingEntry || receiptModal.isDeleting || entryModal.isMarkPaidLoading || receiptModal.isMarkPaidLoading}
      />
    </>
  )

  if (variant === 'page') {
    return (
      <>
        <PageHeader
          theme={groupTheme(groupId)}
          back={`/groups/${groupId}`}
          title="History"
          subtitle={groupPageSubtitle}
        />
        <PageContent className="space-y-4">{listBody}</PageContent>
        {modals}
      </>
    )
  }

  return (
    <section className="space-y-3">
      <h3 className="text-[15px] font-extrabold text-ink">Transactions</h3>
      {listBody}
      {modals}
    </section>
  )
}
