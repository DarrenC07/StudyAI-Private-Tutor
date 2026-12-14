import { useEffect, useState } from 'react'
import { api, type Citation } from '../api'

export const isPdf = (c: Citation) => c.filename.toLowerCase().endsWith('.pdf')

/** Loads a rendered page through the API (so the access token is sent) and frees it when unmounted. */
export function usePageImage(c: Citation | null) {
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const key = c && isPdf(c) ? `${c.document_id}:${c.page}` : null
  useEffect(() => {
    if (!c || !key) return
    let alive = true
    let made: string | null = null
    setUrl(null)
    setFailed(false)
    api.pageImage(c.document_id, c.page).then(
      (u) => (alive ? setUrl((made = u)) : URL.revokeObjectURL(u)),
      () => alive && setFailed(true),
    )
    return () => {
      alive = false
      if (made) URL.revokeObjectURL(made)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return { url, failed }
}

export default function SlideImage({ c, className }: { c: Citation; className?: string }) {
  const { url, failed } = usePageImage(c)
  if (failed) return <div className="ph">Couldn't load page</div>
  if (!url) return <div className="ph">Loading…</div>
  return <img src={url} alt={`${c.filename}, page ${c.page}`} className={className} loading="lazy" />
}

/** A row of slide thumbnails under a tutor answer. Tapping one opens it full size. */
export function Visuals({ items, onOpen }: { items: Citation[]; onOpen?: () => void }) {
  const [open, setOpen] = useState<Citation | null>(null)
  if (!items.length) return null
  return (
    <>
      <div className="visuals">
        {items.map((c) => (
          <button key={`${c.document_id}:${c.page}`} className="visual" onClick={() => { setOpen(c); onOpen?.() }}>
            <SlideImage c={c} />
            <span>{c.filename} p.{c.page}</span>
          </button>
        ))}
      </div>
      {open && (
        <div className="modal" onClick={() => setOpen(null)}>
          <div className="modal-body stack" onClick={(e) => e.stopPropagation()}>
            <div className="row between">
              <strong>{open.filename}, page {open.page}</strong>
              <button className="ghost" onClick={() => setOpen(null)}>Close</button>
            </div>
            <SlideImage c={open} className="slide-full" />
          </div>
        </div>
      )}
    </>
  )
}

const FIGURE = /^\[\[figure:(\d+):([\d,]+)\]\]$/gm

/** Slides shown in the middle of an explanation, where the tutor placed them. One slide is a picture;
 *  an example that runs over several slides is a step-through (arrows or swipe). Tap to enlarge. */
function InlineFigure({ slides, onOpen }: { slides: Citation[]; onOpen?: () => void }) {
  const [i, setI] = useState(0)
  const [open, setOpen] = useState(false)
  const [touchX, setTouchX] = useState<number | null>(null)
  const c = slides[i]
  const many = slides.length > 1
  const go = (d: number) => setI((x) => Math.min(slides.length - 1, Math.max(0, x + d)))
  const swipe = {
    onTouchStart: (e: React.TouchEvent) => setTouchX(e.touches[0].clientX),
    onTouchEnd: (e: React.TouchEvent) => {
      if (touchX === null) return
      const dx = e.changedTouches[0].clientX - touchX
      if (Math.abs(dx) > 40) go(dx < 0 ? 1 : -1)
      setTouchX(null)
    },
  }
  const pages = many ? `pages ${slides[0].page}–${slides[slides.length - 1].page}` : `page ${c.page}`
  const nav = many && (
    <div className="steps">
      <button className="ghost" onClick={() => go(-1)} disabled={i === 0} aria-label="Previous step">‹</button>
      <span>Step {i + 1} of {slides.length} · p.{c.page}</span>
      <button className="ghost" onClick={() => go(1)} disabled={i === slides.length - 1} aria-label="Next step">›</button>
    </div>
  )
  return (
    <figure className="inline-fig">
      <button className="fig-btn" onClick={() => { setOpen(true); onOpen?.() }} aria-label={`Enlarge ${c.filename} page ${c.page}`} {...swipe}>
        <SlideImage c={c} />
      </button>
      {nav}
      <figcaption>{c.filename}, {pages}</figcaption>
      {/* preload the other steps so flipping is instant */}
      {many && <div hidden>{slides.filter((_, j) => j !== i).map((s) => <SlideImage key={s.page} c={s} />)}</div>}
      {open && (
        <div className="modal" onClick={() => setOpen(false)}>
          <div className="modal-body stack" onClick={(e) => e.stopPropagation()} {...swipe}>
            <div className="row between">
              <strong>{c.filename}, page {c.page}</strong>
              <button className="ghost" onClick={() => setOpen(false)}>Close</button>
            </div>
            <SlideImage c={c} className="slide-full" />
            {nav}
          </div>
        </div>
      )}
    </figure>
  )
}

/** Tutor answer text with [[figure:doc:page]] lines replaced by the slide image at that spot.
 *  Older answers without inline figures get their slides as a row underneath instead. */
export function AnswerWithFigures({ text, visuals, render, onOpen }: {
  text: string
  visuals: Citation[]
  render: (md: string) => React.ReactNode
  /** A slide was enlarged (it tells the learning profile this student uses diagrams). */
  onOpen?: () => void
}) {
  const parts: React.ReactNode[] = []
  let last = 0
  let inline = false
  for (const m of text.matchAll(FIGURE)) {
    inline = true
    parts.push(<div key={`t${last}`}>{render(text.slice(last, m.index))}</div>)
    const doc = Number(m[1])
    const slides = m[2].split(',').map(Number).map(
      (page) => visuals.find((v) => v.document_id === doc && v.page === page) ?? { document_id: doc, page, filename: 'Slide.pdf' })
    parts.push(<InlineFigure key={`f${m.index}`} slides={slides} onOpen={onOpen} />)
    last = m.index! + m[0].length
  }
  parts.push(<div key={`t${last}`}>{render(text.slice(last))}</div>)
  return (
    <>
      {parts}
      {!inline && <Visuals items={visuals} onOpen={onOpen} />}
    </>
  )
}
