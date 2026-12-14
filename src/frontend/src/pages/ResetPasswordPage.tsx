import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { api } from '../api'
import { useAuth } from '../auth'

/** Where the "reset your password" email lands: choose a new password, then you're signed in. */
export default function ResetPasswordPage() {
  const { setUser } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      setUser(await api.resetPassword(token, password))
      window.dispatchEvent(new Event('courses-changed'))
      navigate('/', { replace: true })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card card stack">
        <div className="brand auth-brand"><img src="/favicon.svg" alt="" width={32} height={32} /> StudyAI</div>
        <h1>Choose a new password</h1>
        <p className="muted small">You'll be signed out everywhere else, and signed in here.</p>
        <form className="stack" onSubmit={submit}>
          <label>New password <span className="muted">(at least 8 characters)</span>
            <input type="password" required minLength={8} value={password} autoFocus
              onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <button type="submit" disabled={busy || !token}>{busy ? 'One moment…' : 'Save and sign in'}</button>
        </form>
        <p className="small auth-switch"><Link to="/signin" className="inline-link">Back to sign in</Link></p>
      </div>
    </div>
  )
}
