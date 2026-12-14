import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { api, settings } from '../api'
import { initials, useAuth } from '../auth'
import { clearDrafts } from '../drafts'

function Account() {
  const { user, setUser, signOut } = useAuth()
  const navigate = useNavigate()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [msg, setMsg] = useState('')
  if (!user) return null
  if (user.guest) {
    return (
      <section className="stack" id="account">
        <h2>Account</h2>
        <p className="small muted">You're using StudyAI as a guest. Your courses are saved, but only in this browser.
          Create an account or sign in to keep them and use them on other devices; they move into the account.</p>
        <Link to="/signin" className="button-link">Sign in or create an account</Link>
      </section>
    )
  }

  const savePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    try {
      await api.setPassword(next, current)
      setUser({ ...user, has_password: true })
      setCurrent('')
      setNext('')
      setMsg('Password saved. Any other devices signed in to your account were signed out.')
    } catch (err) {
      setMsg((err as Error).message)
    }
  }

  return (
    <section className="stack" id="account">
      <h2>Account</h2>
      <div className="account-row">
        {user.avatar_url
          ? <span className="sb-avatar"><img src={user.avatar_url} alt="" referrerPolicy="no-referrer" /></span>
          : <span className="sb-avatar initials">{initials(user)}</span>}
        <div className="stack" style={{ gap: 0 }}>
          <strong>{user.name || user.email}</strong>
          <span className="small muted">{user.email}</span>
        </div>
      </div>
      <form className="stack" onSubmit={savePassword}>
        <strong className="small">{user.has_password ? 'Change password' : 'Add a password'}</strong>
        {!user.has_password && <span className="small muted">You sign in with Google or GitHub. A password lets you sign in with your email too.</span>}
        {user.has_password && (
          <input type="password" placeholder="Current password" value={current} onChange={(e) => setCurrent(e.target.value)}
            autoComplete="current-password" required />
        )}
        <input type="password" placeholder="New password (at least 8 characters)" value={next} minLength={8}
          onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required />
        <button type="submit" className="ghost">Save password</button>
        {msg && <p className="small">{msg}</p>}
      </form>
      <button className="ghost" onClick={() => signOut().then(() => navigate('/'))}>Sign out</button>
      <YourData />
    </section>
  )
}

/** Download everything, or delete the account and everything in it. */
function YourData() {
  const { user, setUser } = useAuth()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [confirm, setConfirm] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  if (!user) return null

  const download = async () => {
    setMsg('')
    setBusy(true)
    try {
      await api.exportData()
    } catch (err) {
      setMsg((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg('')
    setBusy(true)
    try {
      await api.deleteAccount(user.has_password ? confirm : '', user.has_password ? '' : confirm)
      clearDrafts()
      setUser(null)
      navigate('/', { replace: true })
    } catch (err) {
      setMsg((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="stack">
      <strong className="small">Your data</strong>
      <span className="small muted">A ZIP with your courses' files, questions, answers, chats and study tools.</span>
      <button className="ghost" onClick={download} disabled={busy}>Download my data</button>
      {!open ? (
        <button className="link-btn danger" onClick={() => setOpen(true)}>Delete my account…</button>
      ) : (
        <form className="stack" onSubmit={remove}>
          <span className="small">This deletes your account and every course in it, with all files, questions, answers
            and chats. It can't be undone. {user.has_password ? 'Enter your password to confirm.' : 'Type your email to confirm.'}</span>
          <input type={user.has_password ? 'password' : 'email'} value={confirm} required
            placeholder={user.has_password ? 'Password' : user.email} onChange={(e) => setConfirm(e.target.value)}
            autoComplete={user.has_password ? 'current-password' : 'off'} />
          <div className="row" style={{ gap: 8 }}>
            <button type="submit" className="danger-btn" disabled={busy}>Delete everything</button>
            <button type="button" className="ghost" onClick={() => { setOpen(false); setConfirm('') }}>Cancel</button>
          </div>
        </form>
      )}
      {msg && <p className="small error">{msg}</p>}
    </div>
  )
}

export default function SettingsPage() {
  const { user } = useAuth()
  const [apiUrl, setApiUrl] = useState(settings.apiUrl)
  const [status, setStatus] = useState('')

  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    settings.apiUrl = apiUrl
    try {
      const h = await api.health()
      setStatus(`Connected. AI provider: ${h.provider} (${h.model})`)
    } catch (err) {
      setStatus(`Couldn't reach the server: ${(err as Error).message}`)
    }
  }

  return (
    <section className="stack">
      <h1>Settings</h1>
      {user && (
        <Link to="/learning" className="panel learning-link">
          <strong>How you learn</strong>
          <span className="small muted">See how StudyAI adapts to you, and correct it.</span>
        </Link>
      )}
      <Account />
      <h2>Server</h2>
      <form onSubmit={save} className="stack">
        <label>
          Server URL <span className="muted">(leave blank when the app and API share an address)</span>
          <input value={apiUrl} onChange={(e) => setApiUrl(e.target.value)} placeholder="https://studyai-api.example.com" />
        </label>
        <button type="submit">Save and test</button>
        {status && <p>{status}</p>}
      </form>
      <p className="small"><Link to="/privacy" className="inline-link">Terms &amp; privacy</Link></p>
      {!user && <Link to="/" className="inline-link">Back to sign in</Link>}
    </section>
  )
}
