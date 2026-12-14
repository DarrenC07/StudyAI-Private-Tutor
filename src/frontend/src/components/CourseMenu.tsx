import { useEffect, useRef, useState } from 'react'
import { api, type Course } from '../api'

/** The ⋯ button next to a course: Rename and Delete. Used on the home screen and on the course page. */
export default function CourseMenu({
  course,
  onRenamed,
  onDeleted,
}: {
  course: Course
  onRenamed: (c: Course) => void
  onDeleted: () => void
}) {
  const [menu, setMenu] = useState(false)
  const [dialog, setDialog] = useState<'rename' | 'delete' | null>(null)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menu) return
    const close = (e: Event) => {
      if (!ref.current?.contains(e.target as Node)) setMenu(false)
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setMenu(false)
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('keydown', esc)
    }
  }, [menu])

  const pick = (d: 'rename' | 'delete') => {
    setMenu(false)
    setDialog(d)
  }

  return (
    <div className="course-menu" ref={ref}>
      <button
        className="dots"
        aria-label={`Options for ${course.name}`}
        aria-haspopup="menu"
        aria-expanded={menu}
        onClick={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setMenu((m) => !m)
        }}
      >
        ⋯
      </button>
      {menu && (
        <div className="menu" role="menu">
          <button role="menuitem" onClick={() => pick('rename')}>Rename</button>
          <button role="menuitem" className="danger" onClick={() => pick('delete')}>Delete course…</button>
        </div>
      )}
      {dialog === 'rename' && (
        <RenameDialog course={course} onClose={() => setDialog(null)} onDone={(c) => (setDialog(null), onRenamed(c))} />
      )}
      {dialog === 'delete' && <DeleteDialog course={course} onClose={() => setDialog(null)} onDone={onDeleted} />}
    </div>
  )
}

function RenameDialog({ course, onClose, onDone }: { course: Course; onClose: () => void; onDone: (c: Course) => void }) {
  const [name, setName] = useState(course.name)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || name.trim() === course.name) return onClose()
    setBusy(true)
    try {
      onDone(await api.renameCourse(course.id, name.trim()))
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }
  return (
    <div className="modal" onClick={() => !busy && onClose()}>
      <form className="modal-body stack" onClick={(e) => e.stopPropagation()} onSubmit={save}>
        <strong>Rename course</strong>
        <input value={name} onChange={(e) => setName(e.target.value)} autoFocus onFocus={(e) => e.target.select()} />
        {error && <p className="error small">{error}</p>}
        <div className="row between">
          <button type="button" className="ghost" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" disabled={busy || !name.trim()}>{busy ? 'Saving…' : 'Save'}</button>
        </div>
      </form>
    </div>
  )
}

function DeleteDialog({ course, onClose, onDone }: { course: Course; onClose: () => void; onDone: () => void }) {
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const remove = async () => {
    setBusy(true)
    try {
      await api.deleteCourse(course.id)
      for (const k of [`draft:chat:${course.id}`, `draft:practice-topic:${course.id}`]) localStorage.removeItem(k)
      onDone()
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="modal" onClick={() => !busy && onClose()}>
      <div className="modal-body stack" onClick={(e) => e.stopPropagation()}>
        <strong>Delete {course.name}?</strong>
        <p className="small">
          This permanently removes the course's materials and uploaded files, all generated questions, your answers
          and progress, and the chat history. It can't be undone. Your original files on your computer aren't touched.
        </p>
        <label className="small">
          Type the course name to confirm
          <input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={course.name} autoFocus />
        </label>
        {error && <p className="error small">{error}</p>}
        <div className="row between">
          <button className="ghost" onClick={onClose} disabled={busy}>Cancel</button>
          <button className="danger-btn" onClick={remove} disabled={busy || typed.trim() !== course.name.trim()}>
            {busy ? 'Deleting…' : 'Delete course'}
          </button>
        </div>
      </div>
    </div>
  )
}
