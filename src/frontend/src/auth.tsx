import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, SIGNED_OUT, type User } from './api'
import { clearDrafts } from './drafts'

type Auth = {
  user: User | null
  /** true until the first "who am I" answer arrives */
  checking: boolean
  setUser: (u: User | null) => void
  signOut: () => Promise<void>
}

const AuthContext = createContext<Auth>({ user: null, checking: true, setUser: () => {}, signOut: async () => {} })


export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [checking, setChecking] = useState(true)

  useEffect(() => {
    // Signed in, or else start (or resume) this browser's guest session; a server without guests shows sign-in.
    api.me().catch(() => api.guest()).then(setUser).catch(() => setUser(null)).finally(() => setChecking(false))
    const onSignedOut = () => setUser(null)
    window.addEventListener(SIGNED_OUT, onSignedOut)
    return () => window.removeEventListener(SIGNED_OUT, onSignedOut)
  }, [])

  const signOut = useCallback(async () => {
    await api.logout().catch(() => {})
    clearDrafts()  // drafts live on this device: the next person shouldn't see them
    setUser(null)
  }, [])

  return <AuthContext.Provider value={{ user, checking, setUser, signOut }}>{children}</AuthContext.Provider>
}

export const useAuth = () => useContext(AuthContext)

export function initials(u: User) {
  const src = (u.name || u.email).trim()
  const parts = src.split(/[\s@._-]+/).filter(Boolean)
  return ((parts[0]?.[0] ?? '') + (parts.length > 1 ? parts[1][0] : '')).toUpperCase() || '?'
}
