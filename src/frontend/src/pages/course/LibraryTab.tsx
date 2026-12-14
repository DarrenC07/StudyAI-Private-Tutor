import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, type ToolKind } from '../../api'
import { StudyItemView } from '../../components/StudyItemView'

type Entry = { id: number; kind: ToolKind; title: string; topic: string; created_at: string }

const KIND: Record<ToolKind, { icon: string; label: string }> = {
  flashcards: { icon: '🃏', label: 'Flashcards' },
  cheatsheet: { icon: '📄', label: 'Cheat sheets' },
  exam: { icon: '⏱', label: 'Mock exams' },
  conceptmap: { icon: '🕸', label: 'Concept maps' },
}

/** Everything made with Create, newest first, so nothing gets lost in a long chat. */
export default function LibraryTab({ courseId, active, onAsk }: { courseId: number; active: boolean; onAsk: (q: string) => void }) {
  const [items, setItems] = useState<Entry[] | null>(null)
  const [kind, setKind] = useState<ToolKind | 'all'>('all')
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (active) api.studyItems(courseId).then(setItems).catch((e) => setError(e.message))
  }, [courseId, active])

  const remove = async (e: Entry) => {
    const what = e.kind === 'flashcards' ? ' Its cards also leave your Practice reviews.' : ''
    if (!confirm(`Delete "${e.title}"?${what}`)) return
    await api.deleteStudyItem(e.id)
    setItems((cur) => (cur ?? []).filter((x) => x.id !== e.id))
  }

  const q = query.trim().toLowerCase()
  const shown = (items ?? []).filter((e) => (kind === 'all' || e.kind === kind) &&
    (!q || e.title.toLowerCase().includes(q) || e.topic.toLowerCase().includes(q)))
  const counts = (k: ToolKind) => (items ?? []).filter((e) => e.kind === k).length

  return (
    <div className="stack">
      {error && <p className="error">{error}</p>}
      {items?.length === 0 ? (
        <div className="panel center">
          <p><strong>Nothing here yet.</strong></p>
          <p className="muted">Flashcards, cheat sheets, mock exams and concept maps you make with ✦ Create in <Link to={`/courses/${courseId}/chat`} className="inline-link">Chat</Link> are kept here.</p>
        </div>
      ) : (
        <>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search by title or topic" aria-label="Search" />
          <div className="lib-filters">
            <button className={kind === 'all' ? 'on' : ''} onClick={() => setKind('all')}>All {items ? `(${items.length})` : ''}</button>
            {(Object.keys(KIND) as ToolKind[]).filter((k) => counts(k)).map((k) => (
              <button key={k} className={kind === k ? 'on' : ''} onClick={() => setKind(k)}>{KIND[k].icon} {KIND[k].label} ({counts(k)})</button>
            ))}
          </div>
          {items === null && <p className="muted">Loading…</p>}
          {shown.map((e) => (
            <div key={e.id} className="lib-item">
              <button className="lib-open" onClick={() => setOpen(e.id)}>
                <span className="tool-icon" aria-hidden>{KIND[e.kind].icon}</span>
                <span className="tool-title">
                  <strong>{e.title}</strong>
                  <span className="small muted">{KIND[e.kind].label.replace(/s$/, '')} · {new Date(e.created_at.replace(' ', 'T') + 'Z').toLocaleDateString()}</span>
                </span>
              </button>
              <button className="ghost small-btn" onClick={() => remove(e)} aria-label={`Delete ${e.title}`}>Delete</button>
            </div>
          ))}
          {items && items.length > 0 && shown.length === 0 && <p className="muted">No matches.</p>}
        </>
      )}
      {open !== null && <StudyItemView id={open} onClose={() => setOpen(null)} onAsk={(t) => { setOpen(null); onAsk(t) }} />}
    </div>
  )
}
