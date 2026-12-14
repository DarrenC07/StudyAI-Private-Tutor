import { useEffect, useState } from 'react'
import { Link, NavLink, useLocation } from 'react-router'
import { api, type Course } from '../api'
import { initials, useAuth } from '../auth'
import { TABS } from '../nav'
import Icon from './Icon'

/** Left navigation: StudyAI (home), a course switcher, the current course's sections, and
 *  profile + settings pinned at the bottom. On phones it slides in as a drawer. */
export default function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { pathname } = useLocation()
  const parts = pathname.split('/')
  const courseId = parts[1] === 'courses' ? Number(parts[2]) : null
  const tab = courseId ? (TABS.some((t) => t.key === parts[3]) ? parts[3] : 'chat') : null
  const { user } = useAuth()
  const [courses, setCourses] = useState<Course[]>([])
  const [listOpen, setListOpen] = useState(() => localStorage.getItem('sidebar:courses') !== 'closed')

  useEffect(() => {
    const load = () => api.courses().then(setCourses).catch(() => {})
    load()
    window.addEventListener('courses-changed', load)
    return () => window.removeEventListener('courses-changed', load)
  }, [])
  useEffect(onClose, [pathname]) // eslint-disable-line react-hooks/exhaustive-deps

  const toggleList = () => {
    setListOpen((o) => {
      localStorage.setItem('sidebar:courses', o ? 'closed' : 'open')
      return !o
    })
  }
  const current = courses.find((c) => c.id === courseId)

  return (
    <>
      <div className={`sidebar-backdrop ${open ? 'show' : ''}`} onClick={onClose} aria-hidden />
      <aside className={`sidebar ${open ? 'open' : ''}`} aria-label="Navigation">
        <div className="sb-top">
          <Link to="/" className="brand sb-brand">
            <img src="/favicon.svg" alt="" width={26} height={26} /> StudyAI
          </Link>
          <button className="sb-close" onClick={onClose} aria-label="Close menu"><Icon name="close" /></button>
        </div>

        <button className="sb-section" onClick={toggleList} aria-expanded={listOpen}>
          <span>Courses</span>
          <span className={`chev ${listOpen ? 'up' : ''}`}><Icon name="chevron" size={16} /></span>
        </button>
        {listOpen && (
          <div className="sb-courses">
            {courses.map((c) => (
              <Link key={c.id} to={`/courses/${c.id}/${c.id === courseId ? tab : 'chat'}`}
                className={`sb-course ${c.id === courseId ? 'active' : ''}`} title={c.name}>
                <span className="sb-dot" aria-hidden>{c.name.trim().slice(0, 2).toUpperCase()}</span>
                <span className="sb-name">{c.name}</span>
                {c.due ? <span className="sb-due" title={`${c.due} due for review`}>{c.due}</span> : null}
              </Link>
            ))}
            <Link to="/" className="sb-course sb-new"><Icon name="plus" size={16} /> <span>New course</span></Link>
          </div>
        )}
        {!listOpen && current && <div className="sb-current">{current.name}</div>}

        {courseId ? (
          <nav className="sb-tabs" aria-label={`${current?.name ?? 'Course'} sections`}>
            {TABS.map((t) => (
              <NavLink key={t.key} to={`/courses/${courseId}/${t.key}`} className={tab === t.key ? 'active' : ''}>
                <Icon name={t.icon} /> <span className="sb-label">{t.label}</span>
              </NavLink>
            ))}
          </nav>
        ) : (
          <nav className="sb-tabs">
            <NavLink to="/" className={pathname === '/' ? 'active' : ''}><Icon name="home" /> <span className="sb-label">All courses</span></NavLink>
          </nav>
        )}

        <div className="sb-bottom">
          {user?.guest ? (
            <Link to="/signin" className="sb-profile" title="Sign in or create an account to keep your courses">
              <span className="sb-avatar"><Icon name="user" /></span>
              <span className="sb-who"><strong>Guest</strong><span className="small muted">Sign in to save your courses</span></span>
            </Link>
          ) : (
          <NavLink to="/settings" className={`sb-profile ${pathname === '/settings' ? 'active' : ''}`} title="Account and settings">
            {user?.avatar_url
              ? <span className="sb-avatar"><img src={user.avatar_url} alt="" referrerPolicy="no-referrer" /></span>
              : <span className="sb-avatar initials">{user ? initials(user) : <Icon name="user" />}</span>}
            <span className="sb-who">
              <strong>{user?.name || user?.email.split('@')[0] || 'Account'}</strong>
              <span className="small muted">{user?.email}</span>
            </span>
          </NavLink>
          )}
          <NavLink to="/settings" className={`sb-settings ${pathname === '/settings' ? 'active' : ''}`} aria-label="Settings" title="Settings">
            <Icon name="settings" />
          </NavLink>
        </div>
      </aside>
    </>
  )
}
