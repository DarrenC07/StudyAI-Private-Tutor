import { useEffect, useRef, useState } from 'react'
import { api, type Doc } from '../../api'

export default function MaterialsTab({ courseId, active }: { courseId: number; active: boolean }) {
  const [docs, setDocs] = useState<Doc[]>([])
  const [busy, setBusy] = useState('')
  const [notes, setNotes] = useState<string[]>([])
  const input = useRef<HTMLInputElement>(null)

  const load = () => api.documents(courseId).then(setDocs)
  useEffect(() => {
    if (active) load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [courseId, active])

  const upload = async (files: FileList | null) => {
    if (!files) return
    const msgs: string[] = []
    for (const f of Array.from(files)) {
      setBusy(`Reading ${f.name}…`)
      try {
        const d = await api.upload(courseId, f)
        msgs.push(`${d.filename}: ${d.page_count} pages read.`, ...(d.warnings ?? []).map((w) => `${d.filename}: ${w}`))
      } catch (e) {
        msgs.push(`${f.name}: ${(e as Error).message}`)
      }
    }
    setBusy('')
    setNotes(msgs)
    if (input.current) input.current.value = ''
    load()
  }

  const remove = async (d: Doc) => {
    if (!confirm(`Remove ${d.filename}? Questions already made from it are kept.`)) return
    await api.deleteDocument(d.id)
    load()
  }

  return (
    <div className="stack">
      <label className="dropzone">
        <input ref={input} type="file" multiple accept=".pdf,.pptx,.txt,.md" onChange={(e) => upload(e.target.files)} />
        <strong>Upload slides, notes or PDFs</strong>
        <span className="muted">PDF, PowerPoint (.pptx), .txt or .md</span>
      </label>
      {busy && <p className="muted">{busy}</p>}
      {notes.map((n, i) => <p key={i} className="note">{n}</p>)}
      <ul className="list">
        {docs.map((d) => (
          <li key={d.id} className="row between">
            <span>
              {d.filename} <span className="muted">· {d.page_count} pages</span>
            </span>
            <button className="ghost" onClick={() => remove(d)}>Remove</button>
          </li>
        ))}
      </ul>
    </div>
  )
}
