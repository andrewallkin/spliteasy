/**
 * Money input validation for user-typed amounts — mirrors the backend's
 * validated Money type: exact cents, finite, at most 99 999 999.99.
 */

export const MAX_MONEY = '99999999.99'

export type MoneyParseResult =
  | { ok: true; value: number; text: string }
  | { ok: false; error: string }

/** Validate the text the user typed before converting it to a number. */
export function parseMoneyInput(raw: string): MoneyParseResult {
  const text = raw.trim().replace(/^[Rr]\s*/, '')
  if (text === '') {
    return { ok: false, error: 'Enter an amount' }
  }
  // A trailing "0" beyond two decimals is an exact number of cents by value
  // ("10.500" == R10.50); anything else with 3+ decimals is rejected.
  const normalized = text.replace(/(\.\d\d)0+$/, '$1')
  if (!/^\d+(\.\d+)?$/.test(normalized)) {
    if (/^-?\d*\.\d{3,}$/.test(normalized) || /^\d*\.\d{3,}$/.test(text)) {
      return { ok: false, error: 'Amount must have at most 2 decimal places' }
    }
    return { ok: false, error: 'Enter a valid amount, e.g. 12.50' }
  }
  const value = Number(normalized)
  if (!Number.isFinite(value)) {
    return { ok: false, error: 'Enter a valid amount, e.g. 12.50' }
  }
  const scaled = value * 100
  if (Math.abs(scaled - Math.round(scaled)) > 1e-9) {
    return { ok: false, error: 'Amount must have at most 2 decimal places' }
  }
  if (value > 99_999_999.99) {
    return { ok: false, error: 'Amount must be at most R99999999.99' }
  }
  const roundedText = (Math.round(scaled) / 100).toFixed(2)
  return { ok: true, value: Math.round(scaled) / 100, text: roundedText }
}

/** True when the text is either empty (field not filled yet) or a valid amount. */
export function isMoneyTextValid(raw: string): boolean {
  const text = raw.trim().replace(/^[Rr]\s*/, '')
  if (text === '') return true
  return parseMoneyInput(raw).ok
}
