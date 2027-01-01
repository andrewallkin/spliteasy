/**
 * Largest-remainder (Hamilton) allocation in integer cents — mirrors
 * backend/app/services/allocation.py so frontend previews always match the
 * values the backend saves.
 */

/** Convert a decimal string/number to exact integer cents; NaN when impossible. */
export function toCents(value: string | number): number | null {
  let text = String(value).trim()
  if (text === '') return null
  // Strip a currency symbol prefix like "R"
  text = text.replace(/^[Rr]\s*/, '')
  if (!/^-?\d+(\.\d+)?$/.test(text)) return null
  const scaled = Number(text) * 100
  const rounded = Math.round(scaled)
  if (!Number.isFinite(scaled) || Math.abs(scaled - rounded) > 1e-9) return null
  if (Math.abs(rounded) > 99_999_999 * 100) return null
  return rounded
}

export function centsToDecimalString(cents: number): string {
  return (cents / 100).toFixed(2)
}

/**
 * Split `totalCents` equally among `userIds` (any order).
 * Returns a map from user id to cents. Deterministic: participants are ordered
 * by ascending user id, the first `totalCents % n` of them get one extra cent.
 */
export function allocateEqual(totalCents: number, userIds: string[]): Record<string, number> {
  const ordered = [...userIds].sort()
  const n = ordered.length
  if (n === 0) return {}
  if (totalCents < n) return {} // impossible: caller shows an error
  const base = Math.floor(totalCents / n)
  const remainder = totalCents - base * n
  const out: Record<string, number> = {}
  ordered.forEach((uid, index) => {
    out[uid] = base + (index < remainder ? 1 : 0)
  })
  return out
}

/** Per-person amounts for an equal split, in the given member order. */
export function equalSharesPreview(
  totalCents: number,
  memberIds: string[],
): Record<string, number> {
  const allocated = allocateEqual(totalCents, memberIds)
  if (Object.keys(allocated).length === 0) return {}
  return allocated
}

/** Largest-remainder allocation across arbitrary weights (percentages or shares). */
export function allocateWeights(
  totalCents: number,
  weights: number[],
): number[] {
  const n = weights.length
  if (n === 0 || weights.some((w) => !Number.isFinite(w) || w <= 0)) return []
  const weightSum = weights.reduce((sum, w) => sum + w, 0)
  if (weightSum <= 0) return []
  const ideals = weights.map((w) => (totalCents * w) / weightSum)
  const floors = ideals.map((ideal) => Math.floor(ideal))
  const remainders = ideals.map((ideal, i) => ideal - floors[i])
  let leftover = totalCents - floors.reduce((sum, f) => sum + f, 0)
  const order = weights
    .map((_, i) => i)
    .sort((a, b) => {
      if (remainders[b] !== remainders[a]) return remainders[b] - remainders[a]
      return a - b
    })
  for (const index of order) {
    if (leftover <= 0) break
    floors[index] += 1
    leftover -= 1
  }
  return floors
}
