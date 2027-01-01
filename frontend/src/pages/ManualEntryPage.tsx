import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { SplitEditor } from '@/components/expenses/SplitEditor'
import { createManualEntry, getGroupMembers } from '@/api/groups'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Field } from '@/components/ui/Field'
import { UsersIcon } from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { LoadingSpinner } from '@/components/ui/LoadingSpinner'
import { PageContent, PageHeader } from '@/components/ui/PageHeader'
import { Select } from '@/components/ui/Select'
import { StickyFooter } from '@/components/ui/StickyFooter'
import { useAuth } from '@/context/AuthContext'
import { useToast } from '@/context/ToastContext'
import { groupTheme } from '@/lib/theme'
import { buildSplitsPayload, type SplitDraftState, type SplitMode } from '@/lib/splitPayload'
import type { GroupMember } from '@/types/models'
import { isMoneyTextValid, parseMoneyInput } from '@/utils/money'
import { getErrorMessage } from '@/utils/errors'

const MANUAL_ENTRY_FORM_ID = 'manual-entry-form'

const EMPTY_SPLIT_STATE: SplitDraftState = {
  equalMembers: 'all',
  fullUserId: '',
  percentages: {},
  exactAmounts: {},
  weights: {},
}

export function ManualEntryPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { user } = useAuth()
  const { addToast } = useToast()
  const theme = groupTheme(id)

  const [members, setMembers] = useState<GroupMember[]>([])
  const [membersLoading, setMembersLoading] = useState(true)
  const [description, setDescription] = useState('')
  const [amount, setAmount] = useState('')
  const [paidByUserId, setPaidByUserId] = useState('')
  const [splitMode, setSplitMode] = useState<SplitMode>('equal')
  const [splitState, setSplitState] = useState<SplitDraftState>(EMPTY_SPLIT_STATE)
  const [moneyError, setMoneyError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)

  useEffect(() => {
    async function loadMembers() {
      try {
        const data = await getGroupMembers(id)
        setMembers(data)
        if (data.length > 0) {
          setPaidByUserId(data.find((m) => m.user_id === user?.id)?.user_id ?? data[0].user_id)
        }
      } catch (error) {
        addToast('error', getErrorMessage(error, 'Unable to load group members'))
      } finally {
        setMembersLoading(false)
      }
    }
    void loadMembers()
  }, [id, addToast, user?.id])

  async function onSubmit() {
    if (!user) return
    const parsed = parseMoneyInput(amount)
    if (!parsed.ok) {
      setMoneyError(parsed.error)
      addToast('error', parsed.error)
      return
    }
    if (!description.trim()) return
    setMoneyError(null)
    const splitsResult = buildSplitsPayload(splitMode, parsed.text, members, splitState)
    if (!splitsResult.ok) {
      setMoneyError(splitsResult.error)
      addToast('error', splitsResult.error)
      return
    }

    setIsSubmitting(true)
    try {
      await createManualEntry(id, {
        description,
        total_amount: parsed.text,
        split_type: splitsResult.split_type,
        paid_by: paidByUserId,
        splits: splitsResult.splits,
      })
      addToast('success', 'Expense added')
      navigate(`/groups/${id}`)
    } catch (error) {
      setMoneyError(getErrorMessage(error, 'Unable to create entry'))
      addToast('error', getErrorMessage(error, 'Unable to create entry'))
    } finally {
      setIsSubmitting(false)
    }
  }

  if (membersLoading) {
    return (
      <div className="flex justify-center py-12">
        <LoadingSpinner />
      </div>
    )
  }

  if (members.length < 2) {
    return (
      <>
        <PageHeader theme={theme} back={`/groups/${id}`} title="New expense" />
        <PageContent>
          <EmptyState
            icon={<UsersIcon className="h-8 w-8" />}
            title="Not enough members"
            description="Invite someone to this group before adding expenses."
            action={
              <Button size="lg" className="w-full" onClick={() => navigate(`/groups/${id}`)}>
                Back to group
              </Button>
            }
          />
        </PageContent>
      </>
    )
  }

  const amountInvalid = amount.trim() !== '' && !isMoneyTextValid(amount)
  const amountInvalidForSave = (): boolean => {
    if (amountInvalid) return true
    const parsed = parseMoneyInput(amount)
    return !(parsed.ok && parsed.value > 0)
  }
  const saveDisabled =
    isSubmitting
    || !description.trim()
    || amount.trim() === ''
    || amountInvalidForSave()

  return (
    <>
      <PageHeader theme={theme} back={`/groups/${id}`} title="New expense" />
      <PageContent className="pb-4">
        <form
          id={MANUAL_ENTRY_FORM_ID}
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault()
            void onSubmit()
          }}
        >
          <div>
            <Field
              label="Amount"
              htmlFor="manual-amount"
              error={amountInvalid ? 'Amount must have at most 2 decimal places' : undefined}
            >
              <Input
                id="manual-amount"
                value={amount}
                onChange={(e) => {
                  setAmount(e.target.value)
                  setMoneyError(null)
                }}
                inputMode="decimal"
                placeholder="0.00"
                className="h-16 text-center text-4xl font-extrabold tabular-nums"
              />
            </Field>
          </div>

          <Field label="Description" htmlFor="manual-description">
            <Input
              id="manual-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              maxLength={200}
              placeholder="What was it for?"
            />
          </Field>

          <Field label="Who paid?" htmlFor="manual-paid-by">
            <Select
              id="manual-paid-by"
              value={paidByUserId}
              onChange={(e) => setPaidByUserId(e.target.value)}
            >
              {members.map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {m.display_name}{m.user_id === user?.id ? ' (you)' : ''}
                </option>
              ))}
            </Select>
          </Field>

          <SplitEditor
            mode={splitMode}
            state={splitState}
            members={members}
            amount={amount}
            currentUserId={user?.id}
            onModeChange={(next) => {
              setSplitMode(next)
              if (next === 'full') {
                const other = members.find((m) => m.user_id !== paidByUserId)?.user_id ?? ''
                setSplitState((prev) => ({ ...prev, fullUserId: other }))
              }
            }}
            onStateChange={setSplitState}
          />

          {moneyError && (
            <p className="text-xs font-medium text-rose-500">{moneyError}</p>
          )}
        </form>
      </PageContent>

      <StickyFooter>
        <Button
          type="submit"
          form={MANUAL_ENTRY_FORM_ID}
          variant="accent"
          theme={theme}
          size="lg"
          className="w-full"
          disabled={saveDisabled}
        >
          {isSubmitting ? 'Saving...' : 'Save Expense'}
        </Button>
      </StickyFooter>
    </>
  )
}
