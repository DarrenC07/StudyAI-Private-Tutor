import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, type AttemptResult, type Diagnostic, type PracticePlan, type Question, type StudySession } from '../../api'
import Citations from '../../components/Citations'
import Md from '../../components/Md'
import { useDraft } from '../../drafts'

const TYPE_LABEL = { mcq: 'Multiple choice', short: 'Short answer', application: 'Problem', flashcard: 'Flashcard' }
const SKILL_LABEL = { knowledge: 'Understanding', application: 'Apply it', '': '' }
const REASON_LABEL = { due: '', ahead: '', weak: 'Weak spot', retest: 'Retest after a few days' }

/** Practice has three modes: due reviews (default), the 10-minute diagnostic, and a Study now session. */
type Mode = 'review' | 'diagnostic' | 'study'

export default function PracticeTab({ courseId, active }: { courseId: number; active: boolean }) {
  const [queue, setQueue] = useState<Question[] | null>(null)
  const [topic, setTopic] = useDraft(`practice-topic:${courseId}`)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState(0)
  const [params, setParams] = useSearchParams()
  const concept = params.get('concept') ?? undefined
  const quiz = params.get('quiz')
  const mode: Mode = params.get('mode') === 'diagnostic' ? 'diagnostic' : params.get('mode') === 'study' ? 'study' : 'review'
  const [diag, setDiag] = useState<Diagnostic | null>(null)
  const [session, setSession] = useState<StudySession | null>(null)
  const [loadN, setLoadN] = useState(0)  // bump to load the mode again (a new Study now session, a new diagnostic)
  // How the next questions are written for this student (difficulty, mix, focus); refreshed after each batch.
  const [plan, setPlan] = useState<PracticePlan | null>(null)
  const [planN, setPlanN] = useState(0)
  useEffect(() => {
    if (active) api.practicePlan(courseId).then(setPlan).catch(() => {})
  }, [courseId, active, planN])

  useEffect(() => {
    setQueue(null)
    setDone(0)
    setError('')
    if (mode === 'diagnostic') {
      // Continue an unfinished diagnostic; start one if there is none; a finished one shows its results.
      api.diagnostic(courseId)
        .then((d) => (d ? d : api.startDiagnostic(courseId)))
        .then((d) => { setDiag(d); setQueue(d.questions) })
        .catch((e) => { setError(e.message); setQueue([]) })
      return
    }
    if (mode === 'study') {
      api.studyNow(courseId).then((s) => { setSession(s); setQueue(s.items) })
        .catch((e) => { setError(e.message); setQueue([]) })
      return
    }
    if (concept) setTopic(concept)
    api.due(courseId, concept).then(setQueue).catch((e) => setError(e.message))
  }, [courseId, concept, setTopic, mode, loadN])

  // The diagnostic's results, once its last question is answered.
  useEffect(() => {
    if (mode === 'diagnostic' && queue?.length === 0 && diag && !diag.finished && done > 0)
      api.diagnostic(courseId).then((d) => d && setDiag(d)).catch(() => {})
  }, [mode, queue?.length, diag, done, courseId])

  const retakeDiagnostic = async () => {
    setQueue(null)
    setDone(0)
    try {
      const d = await api.startDiagnostic(courseId)
      setDiag(d)
      setQueue(d.questions)
    } catch (e) {
      setError((e as Error).message)
      setQueue([])
    }
  }

  // Coming back to an empty queue: questions may have become due since.
  useEffect(() => {
    if (active && mode === 'review' && queue?.length === 0) api.due(courseId, concept).then(setQueue).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active])

  // "Quiz me on X" from the chat: fill in the topic and write questions straight away.
  useEffect(() => {
    if (!quiz) return
    setTopic(quiz)
    setParams({}, { replace: true })
    generate(undefined, quiz)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quiz])

  const generate = async (e?: React.FormEvent, forTopic?: string) => {
    e?.preventDefault()
    setBusy(true)
    setError('')
    try {
      const t = (forTopic ?? topic).trim()
      const qs = await api.generate(courseId, { topic: t || undefined, count: 5 })
      if (!qs.length) setError('The AI returned no usable questions. Try again or pick a topic.')
      setPlanN((n) => n + 1)
      setQueue((q) => {
        const fresh = qs.filter((n) => !q?.some((o) => o.id === n.id))
        // A quiz asked for from the chat comes first; otherwise new questions join the end of the queue.
        return forTopic ? [...fresh, ...(q ?? [])] : [...(q ?? []), ...fresh]
      })
    } catch (err) {
      setError((err as Error).message)
    }
    setBusy(false)
  }

  const next = () => {
    setDone((d) => d + 1)
    setQueue((q) => (q ?? []).slice(1))
  }

  // A miss is retested with a different question on the same concept, never the same one again.
  // Written in the background while the student reads the feedback, then queued at the end of this session.
  const [retries, setRetries] = useState<Record<number, RetryState>>({})
  const asked = useRef(new Set<number>())
  const requestRetry = (qid: number, swapInPlace: boolean) => {
    if (asked.current.has(qid)) return
    asked.current.add(qid)
    setRetries((r) => ({ ...r, [qid]: 'writing' }))
    api.retry(qid).then((fresh) => {
      setRetries((r) => ({ ...r, [qid]: 'queued' }))
      setQueue((q) => {
        const rest = (q ?? []).filter((x) => x.id !== fresh.id)
        if (swapInPlace) return rest.map((x) => (x.id === qid ? fresh : x))
        return [...rest, fresh]
      })
    }).catch(() => {
      setRetries((r) => ({ ...r, [qid]: 'failed' }))
      if (swapInPlace) setQueue((q) => (q ?? []).map((x) => (x.id === qid ? { ...x, needs_variant: false } : x)))
    })
  }

  const current = queue?.[0]

  // Missed in an earlier session or a mock exam: swap it for a fresh question before showing it.
  useEffect(() => {
    if (current?.needs_variant) requestRetry(current.id, true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id, current?.needs_variant])

  const reviewLink = <Link to={`/courses/${courseId}/practice`} className="due">back to due reviews</Link>
  const daysText = (n: number | null) => n === null || n < 0 ? '' : n === 0 ? 'exam today' : n === 1 ? 'exam tomorrow' : `exam in ${n} days`

  if (mode === 'diagnostic') {
    const finished = queue?.length === 0 && diag?.finished
    return (
      <div className="stack">
        <div className="panel mode-head">
          <strong>Find your weak spots</strong>
          <p className="small muted">About 10 quick questions, one from each part of the course. Answer without notes: it's a check,
            not a test. Afterwards you'll see which topics to work on first. · <Link to={`/courses/${courseId}/practice`} className="due">back to Practice</Link></p>
        </div>
        {error && <p className="error">{error}</p>}
        {queue === null ? <p className="muted">Writing your questions… (one AI request, usually under a minute)</p>
          : current ? (
            <>
              <p className="muted small">Question {(diag?.answered ?? 0) + done + 1} of {diag?.total ?? queue.length}</p>
              <QuestionCard key={current.id} q={current} onNext={next} onMiss={() => {}} assess />
            </>
          ) : finished && diag ? <DiagnosticResults courseId={courseId} d={diag} onRetake={retakeDiagnostic} />
            : !error ? <p className="muted">Loading…</p> : null}
      </div>
    )
  }

  return (
    <div className="stack">
      {mode === 'study' ? (
        <div className="panel mode-head">
          <strong>Study now</strong>
          {session && (
            <p className="small muted">
              {[session.counts.due && `${session.counts.due} due ${session.counts.due === 1 ? 'review' : 'reviews'}`,
                session.counts.weak && `${session.counts.weak} on weak spots`,
                session.counts.retest && `${session.counts.retest} fresh ${session.counts.retest === 1 ? 'retest' : 'retests'} of topics from a few days ago`,
                session.counts.ahead && `${session.counts.ahead} coming up soon`].filter(Boolean).join(' · ') || 'Nothing to study yet'}
              {daysText(session.days_left) ? ` · ${daysText(session.days_left)}` : ''}
              {' · '}Topics are mixed on purpose: switching between them helps you remember. · {reviewLink}
            </p>
          )}
        </div>
      ) : (
        <div className="row study-now-row">
          <Link className="button-link" to={`/courses/${courseId}/practice?mode=study`}>▶ Study now</Link>
          <span className="small muted">A mixed session: what's due, your weak spots, and retests of topics from a few days ago.</span>
        </div>
      )}
      {mode !== 'study' && <form onSubmit={generate} className="row">
        <input value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="Topic (optional), e.g. recursion" />
        <button type="submit" disabled={busy}>{busy ? 'Writing…' : 'New questions'}</button>
      </form>}
      {plan && mode !== 'study' && (
        <p className="small muted plan-line">
          Level {plan.level} of 5 · {Math.round(plan.knowledge_share * 100)}% understanding / {100 - Math.round(plan.knowledge_share * 100)}% applying
          {!topic.trim() && plan.focus.length ? ` · next up: ${plan.focus[0].concept}` : ''}
          {' · '}<Link to="/learning" className="inline-link">why?</Link>
        </p>
      )}
      {concept && (
        <p className="small">
          Focusing on <strong>{concept}</strong> · <Link to={`/courses/${courseId}/practice`} className="due">back to due reviews</Link>
        </p>
      )}
      {error && <p className="error">{error}</p>}
      {queue === null ? <p className="muted">Loading…</p> : current ? (
        <>
          <p className="muted small">{queue.length} to go{done ? ` · ${done} done this session` : ''}</p>
          {current.needs_variant ? (
            <div className="panel center muted">Writing a new question on {current.concept || 'this concept'} so you're not just
              answering the one you missed again…</div>
          ) : current.type === 'flashcard'
            ? <FlashcardReview key={current.id} q={current} onNext={next} />
            : <QuestionCard key={current.id} q={current} onNext={next} reason={current.reason}
                retry={retries[current.id]} onMiss={() => requestRetry(current.id, false)} />}
        </>
      ) : (
        mode === 'study' ? (
          <div className="panel center">
            <p><strong>{done ? `Session done: ${done} ${done === 1 ? 'question' : 'questions'}.` : 'Nothing to study yet.'}</strong></p>
            <p className="muted">{done ? 'See how your readiness moved in ' : 'Answer some questions first, or take the diagnostic in '}
              <Link to={`/courses/${courseId}/progress`} className="inline-link">Progress</Link>.</p>
            {done ? <button onClick={() => setLoadN((n) => n + 1)}>Another session</button> : null}
          </div>
        ) : (
          <div className="panel center">
            <p><strong>{done ? 'All caught up for now.' : 'Nothing due right now.'}</strong></p>
            <p className="muted">Generate new questions above. Questions come back for review when the scheduler says you're about to forget them.</p>
          </div>
        )
      )}
    </div>
  )
}

type RetryState = 'writing' | 'queued' | 'failed'

function QuestionCard({ q, onNext, retry, onMiss, reason, assess }:
  { q: Question; onNext: () => void; retry?: RetryState; onMiss: () => void; reason?: Question['reason']; assess?: boolean }) {
  const [response, setResponse, clearResponse] = useDraft(`answer:${q.id}`)
  const [result, setResult] = useState<AttemptResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [flagged, setFlagged] = useState(false)

  const [sentAnswer, setSentAnswer] = useState('')
  const submit = async (answer: string) => {
    if (!answer.trim() || busy) return
    setSentAnswer(answer)
    setBusy(true)
    setError('')
    try {
      const r = await api.attempt(q.id, answer)
      setResult(r)
      clearResponse()
      if (!r.correct) onMiss()
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }

  return (
    <article className="panel question">
      {q.retry_of ? <p className="small retry-note">Retest: a new question on something you missed earlier.</p>
        : reason && REASON_LABEL[reason] ? <p className="small retry-note">{REASON_LABEL[reason]}</p> : null}
      <div className="row between small muted">
        <span>{q.skill ? <b className={`skill ${q.skill}`}>{SKILL_LABEL[q.skill]}</b> : null}{TYPE_LABEL[q.type]}{q.concept ? ` · ${q.concept}` : ''}</span>
        {q.flagged && <span className="warn" title="The AI was not fully sure about this answer key">Check answer key</span>}
      </div>
      <div className="prompt"><Md>{q.prompt}</Md></div>

      {q.options ? (
        <div className="options">
          {q.options.map((o) => {
            const cls = result ? (o === result.answer ? 'opt right' : o === sentAnswer ? 'opt wrong' : 'opt') : 'opt'
            return (
              <button key={o} className={cls} disabled={!!result || busy}
                onClick={() => submit(o)}>
                <Md inline>{o}</Md>
              </button>
            )
          })}
        </div>
      ) : (
        <>
          <textarea value={result ? sentAnswer : response} onChange={(e) => setResponse(e.target.value)} rows={4}
            placeholder="Type your answer (it's saved as you type)" disabled={!!result} />
          {!result && <button onClick={() => submit(response)} disabled={busy}>{busy ? 'Grading…' : 'Check answer'}</button>}
        </>
      )}
      {error && <p className="error">{error}</p>}

      {result && (
        <div className={`result ${result.correct ? 'ok' : result.score >= 0.5 ? 'partial' : 'bad'}`}>
          <p><strong>{result.correct ? 'Correct' : result.score >= 0.5 ? 'Partly right' : 'Not yet'}</strong> · {Math.round(result.score * 100)}%</p>
          {result.type !== 'mcq' && <Md>{result.feedback}</Md>}
          <p><strong>Answer key:</strong> <Md inline>{result.answer!}</Md></p>
          {result.explanation && <div className="muted"><Md>{result.explanation}</Md></div>}
          <Citations items={result.citations} />
          {assess ? (
            <p className="small muted">{result.correct ? 'Noted as a strength.' : `${q.concept || 'This topic'} goes on your list to work on.`}</p>
          ) : result.correct ? (
            <p className="small muted">Next review: {new Date(result.next_due).toLocaleString()}</p>
          ) : (
            <p className="small muted">
              {retry === 'failed'
                ? "Couldn't write a new question right now. This concept will come back for review."
                : retry === 'queued'
                  ? `A different question on ${q.concept || 'this concept'} is waiting at the end of this session, to check the idea rather than this question.`
                  : `Writing a different question on ${q.concept || 'this concept'} for later in this session…`}
            </p>
          )}
          <div className="row between">
            <button className="ghost" disabled={flagged} onClick={() => api.flag(q.id).then(() => setFlagged(true))}>
              {flagged ? 'Reported' : 'Answer key looks wrong'}
            </button>
            <button onClick={onNext}>Next</button>
          </div>
        </div>
      )}
    </article>
  )
}

/** A flip card: think of the answer, flip, then say how well you knew it. That rating schedules the next review. */
function FlashcardReview({ q, onNext }: { q: Question; onNext: () => void }) {
  const [flipped, setFlipped] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const rate = async (r: 'again' | 'hard' | 'good' | 'easy') => {
    setBusy(true)
    try {
      await api.attempt(q.id, '', r)
      onNext()
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }
  return (
    <article className="panel question">
      <div className="row between small muted"><span>Flashcard{q.concept ? ` · ${q.concept}` : ''}</span></div>
      <div className="prompt"><Md>{q.prompt}</Md></div>
      {!flipped ? (
        <button onClick={() => setFlipped(true)}>Show answer</button>
      ) : (
        <>
          <div className="flash-back"><Md>{q.answer ?? ''}</Md></div>
          <p className="small muted">How well did you know it?</p>
          <div className="rate-row">
            <button className="ghost" disabled={busy} onClick={() => rate('again')}>Didn't know</button>
            <button className="ghost" disabled={busy} onClick={() => rate('hard')}>Hard</button>
            <button className="ghost" disabled={busy} onClick={() => rate('good')}>Good</button>
            <button className="ghost" disabled={busy} onClick={() => rate('easy')}>Easy</button>
          </div>
          <Citations items={q.citations} />
        </>
      )}
      {error && <p className="error">{error}</p>}
    </article>
  )
}

/** After the diagnostic: which topics to work on first, each linked to its slide and to focused practice. */
function DiagnosticResults({ courseId, d, onRetake }: { courseId: number; d: Diagnostic; onRetake: () => void }) {
  const pct = Math.round((d.score ?? 0) * 100)
  const row = (r: Diagnostic['weak'][number]) => (
    <div key={r.question_id} className="row between diag-row">
      <span><span className={`score-dot ${r.score >= 0.7 ? 'ok' : r.score >= 0.5 ? 'partial' : 'bad'}`} />
        <strong>{r.concept}</strong> <span className="small muted">{r.filename}{r.page ? `, p. ${r.page}` : ''}</span></span>
      <Link className="chip" to={`/courses/${courseId}/practice?concept=${encodeURIComponent(r.concept)}`}>Practice</Link>
    </div>
  )
  return (
    <div className="stack">
      <div className="panel">
        <p><strong>{d.answered} of {d.total} answered · {pct}% right</strong></p>
        <p className="muted small">
          {d.weak.length ? `Start with the ${d.weak.length} ${d.weak.length === 1 ? 'topic' : 'topics'} below. ` : 'No weak topics found: nice. '}
          Every question you answered is now in your reviews, and Study now will mix these topics in until they stick.
        </p>
        <div className="row">
          <Link className="button-link" to={`/courses/${courseId}/practice?mode=study`}>▶ Study now</Link>
          <Link className="chip" to={`/courses/${courseId}/progress`}>See readiness</Link>
        </div>
      </div>
      {d.weak.length ? <div className="panel stack-tight"><p className="small muted">To work on, weakest first</p>{d.weak.map(row)}</div> : null}
      {d.strong.length ? <div className="panel stack-tight"><p className="small muted">Already solid</p>{d.strong.map(row)}</div> : null}
      <button className="ghost" onClick={onRetake}>Take a new diagnostic</button>
    </div>
  )
}
