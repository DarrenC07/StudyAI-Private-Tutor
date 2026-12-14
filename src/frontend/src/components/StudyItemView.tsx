import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type Question, type StudyItem } from '../api'
import Citations from './Citations'
import { asText, cardsCsv, copy, download, fileName, mapPng, savePdf } from './exportItem'
import Md from './Md'
import ScrollJump from './ScrollJump'

const ICON = { flashcards: '🃏', cheatsheet: '📄', exam: '⏱', conceptmap: '🕸' } as const

/** The card a study tool leaves in the chat. "Open" shows it full screen. */
export function StudyItemCard({ item, onAsk }: { item: { id: number; kind: StudyItem['kind']; title: string }; onAsk: (q: string) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" className="tool-card" onClick={() => setOpen(true)}>
        <span className="tool-icon" aria-hidden>{ICON[item.kind]}</span>
        <span className="tool-title">{item.title}</span>
        <span className="tool-open">Open</span>
      </button>
      {open && <StudyItemView id={item.id} onClose={() => setOpen(false)} onAsk={(q) => { setOpen(false); onAsk(q) }} />}
    </>
  )
}

export function StudyItemView({ id, onClose, onAsk }: { id: number; onClose: () => void; onAsk: (q: string) => void }) {
  const [item, setItem] = useState<StudyItem | null>(null)
  const [error, setError] = useState('')
  const [body, setBody] = useState<HTMLDivElement | null>(null)
  useEffect(() => {
    api.studyItem(id).then((it) => {
      setItem(it)
      api.logLearning(it.course_id, [{ kind: 'item_open', detail: it.kind }])  // which tools this student comes back to
    }).catch((e) => setError(e.message))
  }, [id])
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [onClose])
  return (
    <div className="sheet" role="dialog" aria-modal="true">
      <div className="sheet-head row between">
        <strong>{item?.title ?? 'Loading…'}</strong>
        <div className="row">
          {item && <ItemActions item={item} />}
          <button className="ghost" onClick={onClose}>Close</button>
        </div>
      </div>
      <div className="sheet-body" ref={setBody}>
        {error && <p className="error">{error}</p>}
        {item?.kind === 'flashcards' && <Deck item={item} />}
        {item?.kind === 'cheatsheet' && (
          <div className="cheatsheet">
            <Md>{item.markdown ?? ''}</Md>
            <Citations items={item.citations ?? []} />
          </div>
        )}
        {item?.kind === 'exam' && <Exam item={item} onUpdate={setItem} />}
        {item?.kind === 'conceptmap' && <ConceptMap item={item} onAsk={onAsk} />}
        {item && <PrintView item={item} />}
      </div>
      <ScrollJump target={body} bottom={24} />
    </div>
  )
}

/** Copy and Download, like the actions under a message in an AI chat. */
export function ItemActions({ item }: { item: StudyItem }) {
  const [menu, setMenu] = useState(false)
  const [copied, setCopied] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!menu) return
    const close = (e: Event) => { if (!ref.current?.contains(e.target as Node)) setMenu(false) }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [menu])
  const used = (kind: 'item_copy' | 'item_export', format = '') =>
    api.logLearning(item.course_id, [{ kind, detail: format ? `${item.kind}:${format}` : item.kind }])
  const doCopy = async () => {
    used('item_copy')
    if (await copy(asText(item))) {
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    }
  }
  const options: { label: string; run: () => void }[] = [
    { label: 'PDF', run: () => savePdf(item) },
    ...(item.kind === 'flashcards' ? [{ label: 'CSV for Anki / Quizlet', run: () => download(fileName(item, 'csv'), cardsCsv(item), 'text/csv') }] : []),
    ...(item.kind === 'conceptmap' ? [{ label: 'Image (PNG)', run: () => {
      const svg = document.querySelector<SVGSVGElement>('.sheet .concept-map')
      if (svg) mapPng(svg, item)
    } }] : []),
    { label: 'Markdown (.md)', run: () => download(fileName(item, 'md'), asText(item), 'text/markdown') },
  ]
  return (
    <div className="item-actions" ref={ref}>
      <button className="ghost" onClick={doCopy} title="Copy as text">{copied ? '✓ Copied' : 'Copy'}</button>
      <button className="ghost" onClick={() => setMenu((m) => !m)} aria-haspopup="menu" aria-expanded={menu}>Download ▾</button>
      {menu && (
        <div className="menu" role="menu">
          {options.map((o) => <button key={o.label} role="menuitem" onClick={() => { setMenu(false); used('item_export', o.label.split(' ')[0].toLowerCase()); o.run() }}>{o.label}</button>)}
        </div>
      )}
    </div>
  )
}

/** What goes on paper / into the PDF: a clean layout of the item, hidden on screen. */
function PrintView({ item }: { item: StudyItem }) {
  const name = Object.fromEntries((item.nodes ?? []).map((n) => [n.id, n.label]))
  // Rendered straight under <body>, so when printing everything else can be switched off and the
  // item flows over as many pages as it needs.
  return createPortal(
    <div className={`print-area print-root print-${item.kind}`}>
      <h1>{item.title}</h1>
      {item.kind === 'cheatsheet' && <Md>{item.markdown ?? ''}</Md>}
      {item.kind === 'flashcards' && (
        <table className="print-cards">
          <tbody>
            {(item.cards ?? []).map((c, i) => (
              <tr key={c.id}><td>{i + 1}</td><td><Md>{c.front}</Md></td><td><Md>{c.back}</Md></td></tr>
            ))}
          </tbody>
        </table>
      )}
      {item.kind === 'exam' && (
        <>
          <p className="print-note">{(item.questions ?? []).length} questions · {item.minutes} minutes</p>
          <ol>
            {(item.questions ?? []).map((q) => (
              <li key={q.id}>
                <Md>{q.prompt}</Md>
                {q.options ? <ol type="a">{q.options.map((o) => <li key={o}><Md inline>{o}</Md></li>)}</ol>
                  : <div className="print-lines" />}
              </li>
            ))}
          </ol>
          {item.submitted && (
            <>
              <h2>Answer key</h2>
              <ol>{(item.questions ?? []).map((q) => <li key={q.id}><Md>{q.answer ?? ''}</Md></li>)}</ol>
            </>
          )}
        </>
      )}
      {item.kind === 'conceptmap' && (
        <>
          <h2>Ideas</h2>
          <ul>{(item.nodes ?? []).map((n) => <li key={n.id}><b>{n.label}</b>: {n.summary}</li>)}</ul>
          <h2>How they connect</h2>
          <ul>{(item.edges ?? []).map((e, i) => <li key={i}>{name[e.from]} → {e.label} → {name[e.to]}</li>)}</ul>
        </>
      )}
    </div>,
    document.body,
  )
}

// ---------- flashcards ----------

function Deck({ item }: { item: StudyItem }) {
  const cards = item.cards ?? []
  const [i, setI] = useState(0)
  const [flipped, setFlipped] = useState(false)
  const [touchX, setTouchX] = useState<number | null>(null)
  const c = cards[i]
  const go = (d: number) => {
    setFlipped(false)
    setI((x) => Math.min(cards.length - 1, Math.max(0, x + d)))
  }
  if (!c) return <p className="muted">No cards.</p>
  return (
    <div className="stack">
      <p className="small muted">These cards are also in Practice, where they come back on a spaced-repetition schedule.</p>
      <button
        className={`flashcard ${flipped ? 'flipped' : ''}`}
        onClick={() => setFlipped((f) => !f)}
        onTouchStart={(e) => setTouchX(e.touches[0].clientX)}
        onTouchEnd={(e) => {
          if (touchX === null) return
          const dx = e.changedTouches[0].clientX - touchX
          setTouchX(null)
          if (Math.abs(dx) > 40) { e.preventDefault(); go(dx < 0 ? 1 : -1) }
        }}
      >
        <span className="small muted">{flipped ? 'Answer' : 'Question'} · tap to flip</span>
        <Md>{flipped ? c.back : c.front}</Md>
      </button>
      <div className="steps">
        <button className="ghost" onClick={() => go(-1)} disabled={i === 0} aria-label="Previous card">‹</button>
        <span>Card {i + 1} of {cards.length}</span>
        <button className="ghost" onClick={() => go(1)} disabled={i === cards.length - 1} aria-label="Next card">›</button>
      </div>
      {flipped && <Citations items={c.citations} />}
    </div>
  )
}

// ---------- mock exam ----------

function Exam({ item, onUpdate }: { item: StudyItem; onUpdate: (i: StudyItem) => void }) {
  const qs = item.questions ?? []
  const key = `exam:${item.id}`
  const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null') as { started: number; answers: Record<string, string> } | null
  const [started, setStarted] = useState<number | null>(saved?.started ?? null)
  const [answers, setAnswers] = useState<Record<string, string>>(saved?.answers ?? {})
  const [now, setNow] = useState(Date.now())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const result = item.submitted
  const total = (item.minutes ?? 10) * 60_000
  const left = started ? Math.max(0, started + total - now) : total

  useEffect(() => {
    if (!started || result) return
    sessionStorage.setItem(key, JSON.stringify({ started, answers }))
  }, [started, answers, result, key])
  useEffect(() => {
    if (!started || result) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [started, result])

  const submit = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      onUpdate(await api.submitExam(item.id, answers))
      sessionStorage.removeItem(key)
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }
  // Time's up: hand in what's there.
  useEffect(() => {
    if (started && !result && left === 0 && !busy) submit()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [left])

  if (!started && !result) {
    const mcq = qs.filter((q) => q.type === 'mcq').length
    return (
      <div className="panel center stack">
        <p><strong>{qs.length} questions · {item.minutes} minutes</strong></p>
        <p className="muted small">{mcq} multiple choice, {qs.length - mcq} written. Multiple choice is marked exactly, written answers by the AI when you hand in. Every answer then joins your Practice reviews.</p>
        <button onClick={() => { setStarted(Date.now()); setNow(Date.now()) }}>Start</button>
      </div>
    )
  }

  const mm = Math.floor(left / 60_000)
  const ss = Math.floor((left % 60_000) / 1000).toString().padStart(2, '0')
  const answered = qs.filter((q) => (answers[q.id] ?? '').trim()).length
  return (
    <div className="stack">
      {result ? (
        <div className={`result ${result.score >= 0.8 ? 'ok' : result.score >= 0.5 ? 'partial' : 'bad'}`}>
          <p><strong>Score: {Math.round(result.score * 100)}%</strong> · {qs.filter((q) => (result.results[q.id]?.score ?? 0) >= 0.9).length} of {qs.length} fully right</p>
          <p className="small">These questions are now in Practice and will come back for review, the missed ones soonest.</p>
        </div>
      ) : (
        <div className={`timer ${left < 60_000 ? 'low' : ''}`}>
          <span>⏱ {mm}:{ss}</span>
          <span className="small">{answered}/{qs.length} answered</span>
          <button onClick={submit} disabled={busy}>{busy ? 'Marking…' : 'Hand in'}</button>
        </div>
      )}
      {error && <p className="error">{error}</p>}
      {qs.map((q, n) => (
        <ExamQuestion key={q.id} n={n + 1} q={q} value={(result ? result.answers[q.id] : answers[q.id]) ?? ''}
          onChange={(v) => setAnswers((a) => ({ ...a, [q.id]: v }))} graded={result?.results[q.id]} />
      ))}
      {!result && <button onClick={submit} disabled={busy}>{busy ? 'Marking…' : 'Hand in'}</button>}
    </div>
  )
}

function ExamQuestion({ n, q, value, onChange, graded }: {
  n: number; q: Question; value: string; onChange: (v: string) => void; graded?: { score: number; feedback: string }
}) {
  const done = !!graded
  return (
    <article className="panel question">
      <div className="small muted">Question {n} · {q.type === 'mcq' ? 'Multiple choice' : 'Written'}{q.concept ? ` · ${q.concept}` : ''}</div>
      <div className="prompt"><Md>{q.prompt}</Md></div>
      {q.options ? (
        <div className="options">
          {q.options.map((o) => {
            const cls = done ? (o === q.answer ? 'opt right' : o === value ? 'opt wrong' : 'opt') : value === o ? 'opt chosen' : 'opt'
            return <button key={o} className={cls} disabled={done} onClick={() => onChange(o)}><Md inline>{o}</Md></button>
          })}
        </div>
      ) : (
        <textarea rows={4} value={value} disabled={done} onChange={(e) => onChange(e.target.value)} placeholder="Your answer" />
      )}
      {graded && (
        <div className={`result ${graded.score >= 0.9 ? 'ok' : graded.score >= 0.5 ? 'partial' : 'bad'}`}>
          <p><strong>{Math.round(graded.score * 100)}%</strong>{q.type !== 'mcq' && graded.feedback ? <> · {graded.feedback}</> : null}</p>
          <p><strong>Answer key:</strong> <Md inline>{q.answer ?? ''}</Md></p>
          {q.explanation && <div className="muted small"><Md>{q.explanation}</Md></div>}
          <Citations items={q.citations} />
        </div>
      )}
    </article>
  )
}

// ---------- concept map ----------

type P = { x: number; y: number; vx: number; vy: number }

/** A small force-directed layout: linked ideas pull together, all ideas push apart. Deterministic. */
function layout(ids: string[], edges: { from: string; to: string }[], w: number, h: number): Record<string, { x: number; y: number }> {
  const pos: Record<string, P> = {}
  ids.forEach((id, i) => {
    const a = (2 * Math.PI * i) / ids.length
    pos[id] = { x: w / 2 + (w / 3) * Math.cos(a), y: h / 2 + (h / 3) * Math.sin(a), vx: 0, vy: 0 }
  })
  const k = Math.sqrt((w * h) / Math.max(1, ids.length)) * 0.75
  for (let it = 0; it < 400; it++) {
    const t = 1 - it / 400
    for (const a of ids) {
      for (const b of ids) {
        if (a === b) continue
        const dx = pos[a].x - pos[b].x, dy = pos[a].y - pos[b].y
        const d = Math.max(1, Math.hypot(dx, dy))
        const f = (k * k) / d / d
        pos[a].vx += dx * f * 0.05
        pos[a].vy += dy * f * 0.05
      }
    }
    for (const e of edges) {
      const a = pos[e.from], b = pos[e.to]
      if (!a || !b) continue
      const dx = b.x - a.x, dy = b.y - a.y
      const d = Math.max(1, Math.hypot(dx, dy))
      const f = (d - k) / d * 0.05
      a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f
    }
    for (const id of ids) {
      const p = pos[id]
      p.vx += (w / 2 - p.x) * 0.002
      p.vy += (h / 2 - p.y) * 0.002
      const v = Math.hypot(p.vx, p.vy), cap = 20 * t + 1
      if (v > cap) { p.vx = (p.vx / v) * cap; p.vy = (p.vy / v) * cap }
      p.x = Math.min(w - 70, Math.max(70, p.x + p.vx))
      p.y = Math.min(h - 30, Math.max(30, p.y + p.vy))
      p.vx *= 0.6; p.vy *= 0.6
    }
  }
  return Object.fromEntries(ids.map((id) => [id, { x: pos[id].x, y: pos[id].y }]))
}

function wrap(label: string, max = 14): string[] {
  const out: string[] = []
  for (const word of label.split(/\s+/)) {
    const last = out[out.length - 1]
    if (last && (last + ' ' + word).length <= max) out[out.length - 1] = last + ' ' + word
    else out.push(word)
  }
  return out.slice(0, 3)
}

function ConceptMap({ item, onAsk }: { item: StudyItem; onAsk: (q: string) => void }) {
  const nodes = item.nodes ?? []
  const edges = item.edges ?? []
  const scroller = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => setWidth(scroller.current?.clientWidth ?? 600), [])
  // Fit the screen's width (a phone gets a tall map you scroll down, not a wide one you scroll sideways).
  const W = Math.max(320, Math.min(width || 600, Math.max(600, nodes.length * 70)))
  const H = Math.max(480, Math.round((nodes.length * 52 * 600) / W))
  const pos = useMemo(() => layout(nodes.map((n) => n.id), edges, W, H), [item.id, W]) // eslint-disable-line react-hooks/exhaustive-deps
  const [sel, setSel] = useState<string | null>(null)
  const picked = nodes.find((n) => n.id === sel)
  const near = new Set(edges.filter((e) => e.from === sel || e.to === sel).flatMap((e) => [e.from, e.to]))
  return (
    <div className="stack">
      <p className="small muted">Tap an idea to see what it is and how it connects. Scroll to see the whole map.</p>
      <div className="map-scroll" ref={scroller}>
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="concept-map">
          <defs>
            <marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" className="map-arrow" />
            </marker>
          </defs>
          {edges.map((e, i) => {
            const a = pos[e.from], b = pos[e.to]
            if (!a || !b) return null
            const dx = b.x - a.x, dy = b.y - a.y, d = Math.max(1, Math.hypot(dx, dy))
            const ex = b.x - (dx / d) * 34, ey = b.y - (dy / d) * 22
            const on = sel && (e.from === sel || e.to === sel)
            return (
              <g key={i} className={`map-edge ${on ? 'on' : sel ? 'dim' : ''}`}>
                <line x1={a.x} y1={a.y} x2={ex} y2={ey} markerEnd="url(#arrow)" />
                {e.label && <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2 - 4} textAnchor="middle">{e.label}</text>}
              </g>
            )
          })}
          {nodes.map((n) => {
            const p = pos[n.id]
            const lines = wrap(n.label)
            const w = Math.max(...lines.map((l) => l.length)) * 7.5 + 22, h = lines.length * 15 + 14
            const cls = n.id === sel ? 'on' : sel && !near.has(n.id) ? 'dim' : ''
            return (
              <g key={n.id} className={`map-node ${cls}`} onClick={() => setSel(n.id === sel ? null : n.id)} role="button" tabIndex={0}>
                <rect x={p.x - w / 2} y={p.y - h / 2} width={w} height={h} rx={10} />
                {lines.map((l, j) => (
                  <text key={j} x={p.x} y={p.y - h / 2 + 18 + j * 15} textAnchor="middle">{l}</text>
                ))}
              </g>
            )
          })}
        </svg>
      </div>
      {picked && (
        <div className="panel stack map-detail">
          <strong>{picked.label}</strong>
          <Md>{picked.summary}</Md>
          {edges.filter((e) => e.from === picked.id || e.to === picked.id).map((e, i) => {
            const other = nodes.find((n) => n.id === (e.from === picked.id ? e.to : e.from))
            return <p key={i} className="small muted">{e.from === picked.id ? `${picked.label} → ${e.label} → ${other?.label}` : `${other?.label} → ${e.label} → ${picked.label}`}</p>
          })}
          <Citations items={picked.citations} />
          <button onClick={() => onAsk(`Teach me about ${picked.label}`)}>Teach me about {picked.label}</button>
        </div>
      )}
    </div>
  )
}
