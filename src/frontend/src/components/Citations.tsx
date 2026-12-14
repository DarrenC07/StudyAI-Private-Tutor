import { useState } from 'react'
import { api, type Citation } from '../api'
import SlideImage, { isPdf } from './SlideImage'

/** Source chips. Tapping one shows the text of that page so you can check the answer yourself. */
export default function Citations({ items }: { items: Citation[] }) {
  const [open, setOpen] = useState<{ title: string; text: string; c?: Citation } | null>(null)
  if (!items.length) return null
  const show = async (c: Citation) => {
    try {
      const p = await api.page(c.document_id, c.page)
      setOpen({ title: `${p.filename}, page ${p.page}`, text: p.text, c })
    } catch (e) {
      setOpen({ title: 'Source unavailable', text: String(e) })
    }
  }
  return (
    <div className="citations">
      <span className="muted">Sources:</span>
      {items.map((c, i) => (
        <button key={i} className="chip" onClick={() => show(c)}>
          [S{i + 1}] {c.filename} p.{c.page}
        </button>
      ))}
      {open && (
        <div className="modal" onClick={() => setOpen(null)}>
          <div className="modal-body" onClick={(e) => e.stopPropagation()}>
            <div className="row between">
              <strong>{open.title}</strong>
              <button className="ghost" onClick={() => setOpen(null)}>Close</button>
            </div>
            {open.c && isPdf(open.c) && <SlideImage c={open.c} className="slide-full" />}
            <pre className="source-text">{open.text}</pre>
          </div>
        </div>
      )}
    </div>
  )
}
