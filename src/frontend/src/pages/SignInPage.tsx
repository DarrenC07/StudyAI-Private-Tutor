import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { api, type Providers } from '../api'
import { useAuth } from '../auth'

const GOOGLE = 'M21.35 11.1H12v2.98h5.35c-.23 1.4-1.66 4.1-5.35 4.1-3.22 0-5.85-2.67-5.85-5.96S8.78 6.26 12 6.26c1.83 0 3.06.78 3.76 1.45l2.56-2.47C16.68 3.7 14.55 2.75 12 2.75 6.9 2.75 2.75 6.9 2.75 12S6.9 21.25 12 21.25c5.34 0 8.88-3.75 8.88-9.04 0-.6-.07-1.06-.15-1.51z'
const GITHUB = 'M12 2C6.48 2 2 6.58 2 12.25c0 4.53 2.87 8.37 6.84 9.73.5.09.68-.22.68-.49v-1.7c-2.78.62-3.37-1.37-3.37-1.37-.45-1.18-1.11-1.5-1.11-1.5-.91-.64.07-.62.07-.62 1 .07 1.53 1.06 1.53 1.06.89 1.57 2.34 1.12 2.91.85.09-.66.35-1.12.63-1.37-2.22-.26-4.56-1.14-4.56-5.07 0-1.12.39-2.03 1.03-2.75-.1-.26-.45-1.3.1-2.71 0 0 .84-.28 2.75 1.05a9.4 9.4 0 0 1 5 0c1.91-1.33 2.75-1.05 2.75-1.05.55 1.41.2 2.45.1 2.71.64.72 1.03 1.63 1.03 2.75 0 3.94-2.34 4.81-4.57 5.06.36.32.68.94.68 1.9v2.81c0 .27.18.59.69.49A10.26 10.26 0 0 0 22 12.25C22 6.58 17.52 2 12 2z'

function Logo({ d }: { d: string }) {
  return <svg width={20} height={20} viewBox="0 0 24 24" aria-hidden="true"><path d={d} fill="currentColor" /></svg>
}

/** Sign in or create an account: Google, GitHub (when the server has them set up), or email + password. */
export default function SignInPage() {
  const { user, setUser } = useAuth()
  const navigate = useNavigate()
  const guest = !!user?.guest
  const [params] = useSearchParams()
  const [mode, setMode] = useState<'signin' | 'signup' | 'forgot'>('signin')
  const [providers, setProviders] = useState<Providers | null>(null)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [error, setError] = useState(params.get('error') ?? '')
  const [notice, setNotice] = useState(params.get('notice') ?? '')
  const [busy, setBusy] = useState(false)
  const [offline, setOffline] = useState(false)

  useEffect(() => {
    api.providers().then(setProviders).catch(() => setOffline(true))
  }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (mode === 'forgot') {
        await api.forgotPassword(email)
        setNotice('If that email has an account, a link to choose a new password is on its way. It works for an hour.')
        setMode('signin')
        return
      }
      const u = mode === 'signin' ? await api.login(email, password) : await api.signup(email, password, name)
      if ('verify_sent' in u) {  // the account works once the emailed link is opened
        setNotice(`${u.message} (We sent it to ${email}.)`)
        setMode('signin')
        setPassword('')
        return
      }
      setUser(u)
      window.dispatchEvent(new Event('courses-changed'))  // the guest's courses are now the account's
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
        <h1>{mode === 'signin' ? 'Sign in' : mode === 'signup' ? 'Create your account' : 'Reset your password'}</h1>
        <p className="muted small">
          {guest
            ? 'The courses you made in this browser move into your account, with their chats and progress.'
            : 'Your courses, chats and progress follow you to any device you sign in on.'}
        </p>

        {(providers?.google || providers?.github) && (
          <>
            <div className="stack auth-providers">
              {providers.google && <a className="auth-provider" href={api.oauthUrl('google')}><Logo d={GOOGLE} /> Continue with Google</a>}
              {providers.github && <a className="auth-provider" href={api.oauthUrl('github')}><Logo d={GITHUB} /> Continue with GitHub</a>}
            </div>
            <div className="auth-or"><span>or with email</span></div>
          </>
        )}

        <form className="stack" onSubmit={submit}>
          {mode === 'signup' && (
            <label>Name <span className="muted">(optional)</span>
              <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
            </label>
          )}
          <label>Email
            <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
          </label>
          {mode !== 'forgot' && (
            <label>Password {mode === 'signup' && <span className="muted">(at least 8 characters)</span>}
              <input type="password" required minLength={mode === 'signup' ? 8 : undefined} value={password}
                onChange={(e) => setPassword(e.target.value)} autoComplete={mode === 'signin' ? 'current-password' : 'new-password'} />
            </label>
          )}
          {mode === 'forgot' && <p className="small muted">We'll email you a link to choose a new password.</p>}
          {error && <p className="error" role="alert">{error}</p>}
          {notice && <p className="notice" role="status">{notice}</p>}
          {offline && <p className="error">Can't reach the StudyAI server. Is it running? (<Link to="/settings" className="inline-link">server settings</Link>)</p>}
          <button type="submit" disabled={busy}>
            {busy ? 'One moment…' : mode === 'signin' ? 'Sign in' : mode === 'signup' ? 'Create account' : 'Email me a link'}
          </button>
        </form>
        {mode === 'signin' && providers?.email && (
          <p className="small auth-switch">
            <button type="button" className="link-btn" onClick={() => { setMode('forgot'); setError(''); setNotice('') }}>Forgot your password?</button>
          </p>
        )}

        {guest && <p className="small auth-switch"><Link to="/" className="inline-link">Keep using StudyAI without an account</Link></p>}
        {!user && providers?.guests && (
          <p className="small auth-switch">
            <button type="button" className="link-btn" onClick={() => api.guest().then((u) => { setUser(u); navigate('/', { replace: true }) })}>
              Continue without an account
            </button>
          </p>
        )}
        <p className="small muted auth-switch">
          By continuing you agree to the <Link to="/privacy" className="inline-link">terms and privacy note</Link>.
        </p>
        {mode === 'signin' && providers && !providers.password_signup ? (
          <p className="small muted auth-switch">New here? Create your account with Google or GitHub above.</p>
        ) : (
          <p className="small muted auth-switch">
            {mode === 'signin' ? 'New here? ' : mode === 'signup' ? 'Already have an account? ' : ''}
            <button type="button" className="link-btn" onClick={() => { setMode(mode === 'signin' ? 'signup' : 'signin'); setError(''); setNotice('') }}>
              {mode === 'signin' ? 'Create an account' : 'Back to sign in'}
            </button>
          </p>
        )}
      </div>
    </div>
  )
}
