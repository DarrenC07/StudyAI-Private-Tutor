import { useEffect, useState } from 'react'
import { api, type Question } from '../../api'
import Citations from '../../components/Citations'
import Md from '../../components/Md'

/** Questions you've already answered, most recent first. Unanswered ones stay hidden so nothing is spoiled. */
export default function BankTab({ courseId, active }: { courseId: number; active: boolean }) {
  const [qs, setQs] = useState<Question[] | null>(null)
  useEffect(() => {
    if (active) api.questions(courseId).then(setQs)
  }, [courseId, active])

  if (!qs) return <p className="muted">Loading…</p>
  if (!qs.length) return <p className="muted">Questions you answer in Practice show up here, with your answer and the answer key.</p>
  return (
    <div className="stack">
      <p className="muted small">{qs.length} answered · {qs.filter((q) => q.flagged).length} flagged for checking</p>
      {qs.map((q) => {
        const a = q.last_attempt!
        const cls = a.score >= 0.9 ? 'ok' : a.score >= 0.5 ? 'partial' : 'bad'
        return (
          <details key={q.id} className="panel">
            <summary>
              <span className={`score-dot ${cls}`} title={`${Math.round(a.score * 100)}%`} />
              {q.flagged && <span className="warn">Check </span>}
              <Md inline>{q.prompt}</Md>
            </summary>
            {q.options && <ul>{q.options.map((o) => <li key={o}><Md inline>{o}</Md></li>)}</ul>}
            <p><strong>Your answer</strong> ({Math.round(a.score * 100)}%{a.attempts > 1 ? `, ${a.attempts} tries` : ''}): <Md inline>{a.response}</Md></p>
            {a.feedback && q.type !== 'mcq' && <div className="muted"><Md>{a.feedback}</Md></div>}
            <p><strong>Answer key:</strong> <Md inline>{q.answer!}</Md></p>
            {q.explanation && <div className="muted"><Md>{q.explanation}</Md></div>}
            <Citations items={q.citations} />
          </details>
        )
      })}
    </div>
  )
}
