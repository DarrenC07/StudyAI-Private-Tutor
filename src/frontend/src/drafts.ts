import { useCallback, useState } from 'react'

/**
 * Text the user has typed but not sent. Kept in localStorage, so it survives switching tabs,
 * leaving the page and reloading. Cleared when the text is sent.
 */
export function useDraft(key: string, initial = ''): [string, (v: string) => void, () => void] {
  const storageKey = `draft:${key}`
  const [value, setValue] = useState(() => localStorage.getItem(storageKey) ?? initial)
  const set = useCallback(
    (v: string) => {
      setValue(v)
      if (v) localStorage.setItem(storageKey, v)
      else localStorage.removeItem(storageKey)
    },
    [storageKey],
  )
  const clear = useCallback(() => set(''), [set])
  return [value, set, clear]
}

/** Values that can't go in localStorage (e.g. attached File objects): kept for the browser session. */
const memory = new Map<string, unknown>()

/** Forget everything typed or attached on this device (on sign-out, so the next person starts clean). */
export function clearDrafts() {
  memory.clear()
  for (const k of Object.keys(localStorage)) if (k.startsWith('draft:')) localStorage.removeItem(k)
}

export function useMemoryState<T>(key: string, initial: T): [T, (v: T | ((prev: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => (memory.has(key) ? (memory.get(key) as T) : initial))
  const set = useCallback(
    (v: T | ((prev: T) => T)) =>
      setValue((prev) => {
        const next = typeof v === 'function' ? (v as (p: T) => T)(prev) : v
        memory.set(key, next)
        return next
      }),
    [key],
  )
  return [value, set]
}
