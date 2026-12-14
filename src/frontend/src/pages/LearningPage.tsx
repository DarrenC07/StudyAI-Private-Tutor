import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, type LearnerProfile, type PracticePlan, type Trait } from '../api'

const FORMAT: Record<string, string> = { mixed: 'a mix of formats', more_written: 'more written answers', more_mcq: 'more multiple choice' }
const SOURCE: Record<Trait['source'], string> = { you: 'Set by you', learned: 'Learned', default: 'Default' }

/** How the tutor thinks you learn, why, and exactly what it tells the AI. Everything here can be corrected. */
export default function LearningPage() {
  const [p, setP] = useState<LearnerProfile | null>(null)
  const [notes, setNotes] = useState('')
  const [msg, setMsg] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.learnerProfile().then((x) => { setP(x); setNotes(x.notes) }).catch((e) => setError(e.message))
  }, [])

  const update = async (body: Parameters<typeof api.updateLearnerProfile>[0], done = '') => {
    setBusy(true)
    setError('')
    try {
      const x = await api.updateLearnerProfile(body)
      setP(x)
      setMsg(done)
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }

  const reset = async () => {
    if (!confirm('Forget what StudyAI has learned about how you study? Your chats, answers, study tools, notes and your own settings stay.')) return
    setBusy(true)
    try {
      setP(await api.resetLearnerProfile())
      setMsg('Starting fresh. The tutor will learn from what you do from now on.')
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }

  if (error && !p) return <p className="error">{error}</p>
  if (!p) return <p className="muted">Loading…</p>
  const a = p.activity
  const rates = Object.entries(p.suggestion_rates).sort((x, y) => y[1] - x[1])

  return (
    <section className="stack learning">
      <h1>How you learn</h1>
      <p className="muted">
        StudyAI adapts to you from how you use it: the questions you ask, the suggestions you tap, the feedback you give on
        answers, how you work through problems, the study tools you make and how you score in practice. Only your own
        activity is used, never other students'. Nothing is trained on it: it becomes a short note sent with your requests,
        shown at the bottom of this page. Correct anything that's wrong.
      </p>

      <label className="row toggle">
        <input type="checkbox" checked={p.enabled} disabled={busy}
          onChange={(e) => update({ enabled: e.target.checked }, e.target.checked ? 'Personalization is on.' : 'Personalization is off: everyone-the-same answers and typical practice.')} />
        <span><strong>Adapt StudyAI to me</strong></span>
      </label>
      {msg && <p className="small">{msg}</p>}
      {error && <p className="small error">{error}</p>}

      <p className="small muted">
        Learned from {a.questions} questions, {a.suggestions_tapped} suggestions tapped, {a.feedback} pieces of feedback,
        {' '}{a.problems} problems, {a.tools_made} study tools and {a.answers} practice answers.
        {a.questions + a.answers < 10 ? ' Keep studying: until there is enough to go on, you get the standard tutor.' : ''}
      </p>

      <div className={`stack ${p.enabled ? '' : 'disabled'}`}>
        {Object.values(p.traits).map((t) => (
          <div key={t.key} className="panel trait">
            <div className="row between">
              <strong>{t.label}</strong>
              <span className={`badge ${t.source}`}>{SOURCE[t.source]}</span>
            </div>
            <select value={t.source === 'you' ? t.value : 'auto'} disabled={busy || !p.enabled} aria-label={t.label}
              onChange={(e) => update({ overrides: { [t.key]: e.target.value } }, 'Saved.')}>
              <option value="auto">Automatic: {t.options[t.learned]}</option>
              {Object.entries(t.options).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
            <span className="small muted">{t.reason}</span>
          </div>
        ))}

        {rates.length > 0 && (
          <div className="panel">
            <strong>Suggestions you tap</strong>
            <p className="small muted">The ones you use most are offered first.</p>
            {rates.map(([k, v]) => (
              <div key={k} className="rate-row-bar">
                <span className="small">{p.kind_labels[k] ?? k}</span>
                <div className="bar"><div className="fill ok" style={{ width: `${Math.round(v * 100)}%` }} /></div>
                <span className="small muted">{Math.round(v * 100)}%</span>
              </div>
            ))}
          </div>
        )}

        <div className="panel stack">
          <strong>Anything the tutor should know about you?</strong>
          <span className="small muted">In your own words, e.g. "English is my second language", "I'm a visual learner",
            "my exam is open-book". Sent with your requests.</span>
          <textarea rows={3} maxLength={600} value={notes} onChange={(e) => setNotes(e.target.value)} disabled={busy || !p.enabled} />
          <button className="ghost" disabled={busy || notes === p.notes} onClick={() => update({ notes }, 'Saved.')}>Save note</button>
        </div>

        {p.courses.length > 0 && <h2>Practice, course by course</h2>}
        {p.courses.map((c) => <PlanCard key={c.course_id} courseId={c.course_id} name={c.name} plan={c.plan} />)}

        <details className="panel">
          <summary><strong>What the tutor is told</strong></summary>
          <p className="small muted">Added to each chat answer:</p>
          <pre className="prompt-preview">{p.prompt_preview.chat || '(nothing yet: you get the standard tutor)'}</pre>
          {p.prompt_preview.practice && <>
            <p className="small muted">Added when writing practice questions{p.courses[0] ? ` (${p.courses[0].name})` : ''}:</p>
            <pre className="prompt-preview">{p.prompt_preview.practice}</pre>
          </>}
          {p.prompt_preview.feedback && <>
            <p className="small muted">Added when marking your written answers:</p>
            <pre className="prompt-preview">{p.prompt_preview.feedback}</pre>
          </>}
        </details>
      </div>

      <button className="ghost" onClick={reset} disabled={busy}>Start fresh</button>
      <p className="small muted">Deleting your account deletes all of this too. <Link to="/settings" className="inline-link">Settings</Link></p>
    </section>
  )
}

export function PlanCard({ courseId, name, plan }: { courseId: number; name?: string; plan: PracticePlan }) {
  const k = Math.round(plan.knowledge_share * 100)
  return (
    <div className="panel stack plan">
      {name && <Link to={`/courses/${courseId}/practice`} className="inline-link"><strong>{name}</strong></Link>}
      <span>Level <strong>{plan.level} of 5</strong>: {plan.level_label}.</span>
      <span className="small">{k}% understanding, {100 - k}% applying it · {FORMAT[plan.format] ?? plan.format}
        {plan.recent_accuracy !== null ? ` · recent score ${Math.round(plan.recent_accuracy * 100)}%` : ''}</span>
      {plan.focus.length > 0 && (
        <span className="small">Next up: {plan.focus.map((f) => `${f.concept} (${f.reason})`).join('; ')}</span>
      )}
      {plan.reasons.map((r, i) => <span key={i} className="small muted">{r}</span>)}
    </div>
  )
}
