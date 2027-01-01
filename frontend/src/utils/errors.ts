import { isAxiosError } from 'axios'

export type BalanceChangeLine = {
  user_id: string
  display_name: string
  before: string
  after: string
}

/** Structured detail returned by 409s that need a balance-change confirmation. */
export type BalanceChangeDetail = {
  code: string
  message: string
  changes: BalanceChangeLine[]
}

export function getErrorMessage(error: unknown, fallback = 'Something went wrong') {
  if (typeof error === 'string') return error
  if (error && typeof error === 'object' && 'response' in error) {
    const maybeResponse = error as { response?: { data?: { detail?: string | { message?: string } } } }
    const detail = maybeResponse.response?.data?.detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      const message = (detail as { message?: string }).message
      if (message) return message
    }
    if (typeof detail === 'string') return detail
    return fallback
  }
  return fallback
}

/** Message for window.alert when the API rejects the email allowlist; null if a different error. */
export function getEmailAllowlistRejectionMessage(error: unknown): string | null {
  if (!isAxiosError(error) || error.response?.status !== 403) return null
  const msg = getErrorMessage(error, '')
  if (!msg.includes('not allowed to use this application')) return null
  return msg
}

/**
 * Extract a structured balance-change confirmation payload from a 409 response.
 * String details still work with getErrorMessage; this handles the object form.
 */
export function getBalanceChangeDetail(error: unknown): BalanceChangeDetail | null {
  if (!isAxiosError(error)) return null
  const detail = error.response?.data?.detail as BalanceChangeDetail | string | undefined
  if (
    detail &&
    typeof detail === 'object' &&
    'code' in detail &&
    'changes' in detail &&
    Array.isArray((detail as BalanceChangeDetail).changes)
  ) {
    return detail as BalanceChangeDetail
  }
  return null
}
