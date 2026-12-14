import { useState } from 'react'
import { Link, Route, Routes, useLocation } from 'react-router'
import Icon from './components/Icon'
import ScrollJump from './components/ScrollJump'
import Sidebar from './components/Sidebar'
import { useAuth } from './auth'
import CoursePage from './pages/CoursePage'
import CoursesPage from './pages/CoursesPage'
import LearningPage from './pages/LearningPage'
import PrivacyPage from './pages/PrivacyPage'
import ResetPasswordPage from './pages/ResetPasswordPage'
import SettingsPage from './pages/SettingsPage'
import SignInPage from './pages/SignInPage'

export default function App() {
  const [menu, setMenu] = useState(false)
  const { pathname } = useLocation()
  const { user, checking } = useAuth()
  if (checking) return null
  if (pathname === '/reset') return <ResetPasswordPage />  // the link in a "reset your password" email
  if (!user && pathname === '/privacy') return <PrivacyPage standalone />  // readable before signing up
  if (!user || pathname === '/signin') {
    // Server settings stay reachable before signing in (e.g. pointing the app at a deployed server).
    return !user && pathname === '/settings' ? <main className="app"><SettingsPage /></main> : <SignInPage />
  }
  return (
    <div className="shell">
      <Sidebar open={menu} onClose={() => setMenu(false)} />
      <div className="app">
        {/* Phones: the sidebar is a drawer behind this button. */}
        <header className="topbar mobile-only">
          <button className="ghost icon-btn" onClick={() => setMenu(true)} aria-label="Open menu"><Icon name="menu" /></button>
          <Link to="/" className="brand"><img src="/favicon.svg" alt="" width={26} height={26} /> StudyAI</Link>
          <Link to="/settings" className={`icon-btn muted ${pathname === '/settings' ? 'active' : ''}`} aria-label="Settings"><Icon name="settings" /></Link>
        </header>
        <main>
          <Routes>
            <Route path="/" element={<CoursesPage />} />
            <Route path="/courses/:id/*" element={<CoursePage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/learning" element={<LearningPage />} />
            <Route path="/privacy" element={<PrivacyPage />} />
          </Routes>
        </main>
        <ScrollJump />
      </div>
    </div>
  )
}
