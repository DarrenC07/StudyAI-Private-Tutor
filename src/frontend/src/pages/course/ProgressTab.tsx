import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, type Mastery, type Readiness } from '../../api'

function level(m: number) {
  if (m >= 0.85) return { label: 'Strong', cls: 'ok' }
  if (m >= 0.6) return { label: 'Getting there', cls: 'partial' }
  return { label: 'Weak', cls: 'bad' }
}

export default function ProgressTab({ courseId, active }: { courseId: number; active: boolean }) {
  const [rows, setRows] = useState<Mastery[] | null>(null)
  const [error, setError] = useState('')
  const [ready, setReady] = useState<Readiness | null>(null)
  const [readyN, setReadyN] = useState(0)
  useEffect(() => {
    if (active) api.mastery(courseId).then(setRows).catch((e) => setError(e.message))
  }, [courseId, active])
  useEffect(() => {
    if (active) api.readiness(courseId).then(setReady).catch(() => {})
  }, [courseId, active, readyN])

  if (error) return <p className="error">{error}</p>
  if (!rows) return <p className="muted">Loading…</p>
  const head = <ReadinessPanel courseId={courseId} r={ready} onChanged={() => setReadyN((n) => n + 1)} />
  if (!rows.length) return (
    <div className="stack">
      {head}
      <p className="muted">No concepts yet. Take the diagnostic above, or generate and answer some questions in Practice.</p>
    </div>
  )

  const practised = rows.filter((r) => r.mastery !== null)
  return (
    <div className="stack">
      {head}
      <p className="muted small">
        Weakest first. Mastery weighs your recent answers most. {practised.length} of {rows.length} concepts practised.
        {' '}<Link to="/learning" className="inline-link">How practice adapts to you</Link>
      </p>
      {rows.map((r) => {
        const lv = r.mastery === null ? null : level(r.mastery)
        return (
          <div key={r.concept} className="panel mastery">
            <div className="row between">
              <strong>{r.concept}</strong>
              <Link className="chip" to={`/courses/${courseId}/practice?concept=${encodeURIComponent(r.concept)}`}>
                Practice
              </Link>
            </div>
            {lv ? (
              <>
                <div className="bar"><div className={`fill ${lv.cls}`} style={{ width: `${Math.round(r.mastery! * 100)}%` }} /></div>
                <span className="small muted">
                  {lv.label} · {Math.round(r.mastery! * 100)}% · {r.attempts} {r.attempts === 1 ? "answer" : "answers"} · {r.questions} {r.questions === 1 ? "question" : "questions"}
                  {r.due ? ` · ${r.due} due` : ''}
                </span>
              </>
            ) : (
              <span className="small muted">Not practised yet · {r.questions} {r.questions === 1 ? "question" : "questions"}</span>
            )}
          </div>
        )
      })}
    </div>
  )
}

/** Exam readiness: a single number, its trend, the exam countdown, and the next step. */
function ReadinessPanel({ courseId, r, onChanged }: { courseId: number; r: Readiness | null; onChanged: () => void }) {
  const [saving, setSaving] = useState(false)
  if (!r) return null
  const pct = Math.round(r.readiness * 100)
  const d = r.diagnostic
  const setDate = async (v: string) => {
    setSaving(true)
    try { await api.setExamDate(courseId, v || null) } finally { setSaving(false); onChanged() }
  }
  const left = r.days_left
  const countdown = left === null ? null : left < 0 ? 'Exam date has passed' : left === 0 ? 'Exam today'
    : left === 1 ? 'Exam tomorrow' : `${left} days to the exam`
  const first = r.trend[0]
  return (
    <div className="panel readiness">
      <div className="row between wrap">
        <div>
          <div className="small muted">Exam readiness</div>
          <div className="ready-num">{pct}%</div>
          <div className="small muted">
            {r.mastered} of {r.concepts} {r.concepts === 1 ? 'topic' : 'topics'} mastered
            {first && r.trend.length > 1 ? ` · ${first.readiness * 100 <= pct ? '+' : ''}${pct - Math.round(first.readiness * 100)} points since ${new Date(first.date + 'T12:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}` : ''}
          </div>
        </div>
        <Sparkline points={r.trend.map((p) => p.readiness)} />
      </div>
      <div className="row wrap">
        <label className="small muted exam-date">Exam date{' '}
          <input type="date" value={r.exam_date ?? ''} disabled={saving} onChange={(e) => setDate(e.target.value)} />
        </label>
        {countdown && <span className="small"><strong>{countdown}</strong></span>}
        {r.exam_date && <button className="link-btn" onClick={() => setDate('')}>clear</button>}
      </div>
      <div className="row wrap">
        <Link className="button-link" to={`/courses/${courseId}/practice?mode=study`}>▶ Study now</Link>
        {!d ? <Link className="chip" to={`/courses/${courseId}/practice?mode=diagnostic`}>Find my weak spots (10 min)</Link>
          : !d.finished ? <Link className="chip" to={`/courses/${courseId}/practice?mode=diagnostic`}>Finish the diagnostic ({d.answered} of {d.total})</Link>
          : <Link className="chip" to={`/courses/${courseId}/practice?mode=diagnostic`}>Diagnostic: {Math.round((d.score ?? 0) * 100)}% · see results</Link>}
      </div>
      <p className="small muted">Readiness is your average mastery over every topic found in this course so far; topics you haven't
        practised count as 0. {left !== null && left >= 0 && left <= 21 ? 'Study now sessions get longer as the exam gets close.' : 'Set an exam date and Study now paces itself to it.'}</p>
    </div>
  )
}

function Sparkline({ points }: { points: number[] }) {
  if (points.length < 2) return null
  const w = 160, h = 48, pad = 4
  const xy = points.map((v, i) => [pad + (i * (w - 2 * pad)) / (points.length - 1), h - pad - v * (h - 2 * pad)])
  return (
    <svg className="sparkline" width={w} height={h} viewBox={`0 0 ${w} ${h}`} role="img" aria-label="Readiness over time">
      <line x1={pad} x2={w - pad} y1={h - pad} y2={h - pad} className="spark-base" />
      <polyline points={xy.map((p) => p.join(',')).join(' ')} className="spark-line" />
      <circle cx={xy[xy.length - 1][0]} cy={xy[xy.length - 1][1]} r={3} className="spark-dot" />
    </svg>
  )
}
