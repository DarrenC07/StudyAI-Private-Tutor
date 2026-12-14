import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { api, type ChatMessage, type Citation, type Diagnostic, type LearningEvent, type Suggestion, type ToolKind } from '../../api'
import Citations from '../../components/Citations'
import { AnswerWithFigures } from '../../components/SlideImage'
import { copy } from '../../components/exportItem'
import Md from '../../components/Md'
import { StudyItemCard } from '../../components/StudyItemView'
import { useDraft, useMemoryState } from '../../drafts'

type Attachment = { file: File; preview?: string }
type Pending = { question: string; files: Attachment[]; error?: string; making?: string }

const TOOLS: { kind: ToolKind; label: string; hint: string }[] = [
  { kind: 'flashcards', label: '🃏 Flashcards', hint: 'Flip cards that join your spaced-repetition reviews' },
  { kind: 'cheatsheet', label: '📄 Cheat sheet', hint: 'One printable page of condensed notes' },
  { kind: 'exam', label: '⏱ Mock exam', hint: 'Timed, mixed questions, marked when you hand in' },
  { kind: 'conceptmap', label: '🕸 Concept map', hint: 'How the main ideas connect' },
]

// Photos (incl. iPhone HEIC), PDF, PowerPoint, Word, text and code files.
const ACCEPT = 'image/*,.heic,.heif,.pdf,.pptx,.docx,.txt,.md,.csv,.json,.sql,.py,.java,.c,.cpp,.js,.ts,.html'
const MAX_FILES = 5

function attach(file: File): Attachment {
  return { file, preview: file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined }
}

/** The course home: a chat with the tutor, grounded in this course's materials. */
export default function ChatTab({ courseId, courseName, active, ask }: {
  courseId: number; courseName: string; active: boolean; ask?: { text: string; n: number } | null
}) {
  const [messages, setMessages] = useState<ChatMessage[] | null>(null)
  const [docCount, setDocCount] = useState<number | null>(null)
  const [q, setQ, clearQ] = useDraft(`chat:${courseId}`)
  const [files, setFiles] = useMemoryState<Attachment[]>(`chat-files:${courseId}`, [])
  const [pending, setPending] = useState<Pending | null>(null)
  const [dragging, setDragging] = useState(false)
  const [hint, setHint] = useState('')
  const picker = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const [starters, setStarters] = useState<Suggestion[]>([])
  const [creating, setCreating] = useState<ToolKind | null | 'menu'>(null)
  const [toolTopic, setToolTopic] = useState('')
  const navigate = useNavigate()

  useEffect(() => {
    api.chat(courseId).then(setMessages).catch(() => setMessages([]))
  }, [courseId])
  // How this student likes problems paced (their learning profile): one step at a time, or bigger steps.
  const [pacing, setPacing] = useState<'guided' | 'brisk'>('guided')
  useEffect(() => {
    if (active) api.learnerProfile().then((p) => setPacing(p.enabled && p.traits.pacing?.value === 'brisk' ? 'brisk' : 'guided')).catch(() => {})
  }, [active])
  const log = (events: LearningEvent[]) => api.logLearning(courseId, events)
  useEffect(() => {
    if (active) api.documents(courseId).then((d) => setDocCount(d.length)).catch(() => {})
  }, [courseId, active])
  useEffect(() => {
    if (active && docCount) api.starters(courseId).then(setStarters).catch(() => {})
  }, [courseId, active, docCount])
  useEffect(() => {
    if (active) bottom.current?.scrollIntoView({ block: 'end' })
  }, [messages, pending, active])

  const add = (list: FileList | File[] | null) => {
    if (!list) return
    const incoming = Array.from(list)
    setFiles((cur) => {
      const next = [...cur, ...incoming.map(attach)]
      setHint(next.length > MAX_FILES ? `Only ${MAX_FILES} files can be attached; extra ones were left out.` : '')
      return next.slice(0, MAX_FILES)
    })
  }
  const remove = (i: number) => setFiles((cur) => cur.filter((_, j) => j !== i))

  // Paste a screenshot straight in (desktop), only while this tab is showing.
  useEffect(() => {
    if (!active) return
    const onPaste = (e: ClipboardEvent) => {
      const imgs = Array.from(e.clipboardData?.files ?? []).filter((f) => f.type.startsWith('image/'))
      if (imgs.length) {
        e.preventDefault()
        add(imgs)
      }
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active])

  // Suggested next prompts: course-based starters before the first message, then the tutor's own
  // next-step ideas after each answer. What the student taps, skips or types instead is logged.
  const last = messages?.length ? messages[messages.length - 1] : null
  const chips: Suggestion[] = pending ? [] : last ? last.suggestions ?? [] : messages ? starters : []
  const chipSource = last ? 'followup' as const : 'starter' as const
  const chipKey = `${courseId}:${last?.id ?? 'start'}`
  useEffect(() => {
    if (!active || !chips.length) return
    const seenKey = `sugg-shown:${courseId}`
    const seen: string[] = JSON.parse(localStorage.getItem(seenKey) ?? '[]')
    if (seen.includes(chipKey)) return
    localStorage.setItem(seenKey, JSON.stringify([...seen, chipKey].slice(-50)))
    api.logSuggestions(courseId, chips.map((c) => ({
      event: 'shown', source: chipSource, kind: c.kind, text: c.text, chat_message_id: last?.id ?? null })))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chipKey, chips.length, active])

  const logChoice = (picked: Suggestion | null, ownText = '') => {
    if (!chips.length) return
    const base = { source: chipSource, chat_message_id: last?.id ?? null }
    api.logSuggestions(courseId, [
      ...chips.map((c) => ({ ...base, event: c === picked ? 'clicked' as const : 'ignored' as const, kind: c.kind, text: c.text })),
      ...(picked ? [] : [{ ...base, event: 'typed_own' as const, kind: '', text: ownText }]),
    ])
  }

  const input = useRef<HTMLTextAreaElement>(null)
  const pick = (c: Suggestion) => {
    logChoice(c)
    if (c.kind === 'attempt') {  // the student writes their attempt; the tutor picks up from it
      setQ("Here's what I tried: ")
      setTimeout(() => input.current?.focus(), 0)
      return
    }
    if (c.kind === 'quiz') navigate(`/courses/${courseId}/practice?quiz=${encodeURIComponent(c.topic || c.text)}`)
    else send(undefined, c.text)
  }

  const send = async (e?: React.FormEvent, chip?: string) => {
    e?.preventDefault()
    const question = (chip ?? q).trim()
    if ((!question && !files.length) || pending) return
    if (!chip) logChoice(null, question)
    const sent = files
    setPending({ question, files: sent })
    if (!chip) clearQ()
    setFiles([])
    setHint('')
    try {
      const m = sent.length
        ? await api.askFiles(courseId, question, sent.map((a) => a.file))
        : await api.ask(courseId, question)
      setMessages((cur) => [...(cur ?? []), { ...m, previews: sent.map((a) => a.preview) } as ChatMessage])
      setPending(null)
    } catch (err) {
      // Put the text and files back so nothing typed is lost.
      if (!chip) setQ(question)
      setFiles(sent)
      setPending({ question, files: sent, error: (err as Error).message })
    }
  }

  const makeTool = async (kind: ToolKind) => {
    if (pending) return
    const topic = toolTopic.trim()
    const label = TOOLS.find((t) => t.kind === kind)!.label.replace(/^\S+\s/, '')
    const question = `Create ${kind === 'flashcards' ? 'flashcards' : `a ${label.toLowerCase()}`}${topic ? ` on ${topic}` : ''}`
    setCreating(null)
    setToolTopic('')
    setPending({ question, files: [], making: label.toLowerCase() })
    try {
      const m = await api.makeTool(courseId, kind, topic)
      setMessages((cur) => [...(cur ?? []), m])
      setPending(null)
    } catch (err) {
      setPending({ question, files: [], error: (err as Error).message })
    }
  }

  // A question sent here from another tab (e.g. "Teach me about X" in the Library).
  useEffect(() => {
    if (ask) send(undefined, ask.text)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ask?.n])

  const clear = async () => {
    if (!confirm('Clear this conversation? Your course materials and practice are not affected.')) return
    await api.clearChat(courseId)
    setMessages([])
  }

  return (
    <div className="chat">
      <div className="chat-log">
        {(messages?.length ?? 0) > 0 && (
          <button type="button" className="link-btn clear-chat" onClick={clear}>Clear conversation</button>
        )}
        <Welcome courseId={courseId} courseName={courseName} docCount={docCount} />
        {messages?.map((m) => (
          <div key={m.id} className="turn">
            {(m.question || m.attachments.length > 0) && (
              <div className="bubble me">
                {m.question && <p>{m.question}</p>}
                {m.attachments.length > 0 && (
                  <AttachmentChips names={m.attachments} previews={(m as ChatMessage & { previews?: (string | undefined)[] }).previews} />
                )}
              </div>
            )}
            <div className="bubble tutor">
              {m.notes.map((n, j) => <p key={j} className="small warn">{n}</p>)}
              {m.steps && m.steps.length > 1
                ? <StepByStep steps={m.steps} visuals={m.visuals ?? []} pacing={pacing}
                    onLog={(e) => log(e.map((x) => ({ ...x, chat_message_id: m.id })))} />
                : <AnswerWithFigures text={m.answer} visuals={m.visuals ?? []} render={(t) => <Md>{t}</Md>}
                    onOpen={() => log([{ kind: 'figure_open', chat_message_id: m.id }])} />}
              {m.item && <StudyItemCard item={m.item} onAsk={(t) => send(undefined, t)} />}
              {!m.item && !(m.steps && m.steps.length > 1) && (
                <MessageActions text={m.answer} onFeedback={(detail) => log([{ kind: 'feedback', detail, chat_message_id: m.id }])} />
              )}
              <Citations items={m.citations} />
            </div>
          </div>
        ))}
        {pending && (
          <div className="turn">
            <div className="bubble me">
              {pending.question && <p>{pending.question}</p>}
              {pending.files.length > 0 && <AttachmentChips names={pending.files.map((f) => f.file.name)} previews={pending.files.map((f) => f.preview)} />}
            </div>
            <div className="bubble tutor">
              {pending.error ? (
                <p className="error">{pending.error} <button className="ghost small-btn" onClick={() => setPending(null)}>Dismiss</button></p>
              ) : <p className="muted typing">{pending.making ? `Making your ${pending.making}… this takes a few seconds.` : 'Thinking…'}</p>}
            </div>
          </div>
        )}
        <div ref={bottom} />
      </div>

      <form
        onSubmit={send}
        className={`ask-box chat-input ${dragging ? 'dragging' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); add(e.dataTransfer.files) }}
      >
        {creating && (
          <div className="create-panel">
            <div className="row between"><strong className="small">Create from your materials</strong>
              <button type="button" className="link-btn" onClick={() => setCreating(null)}>Cancel</button></div>
            <input value={toolTopic} onChange={(e) => setToolTopic(e.target.value)}
              placeholder="Topic (optional), e.g. B+ trees or weeks 1-3" aria-label="Topic" />
            <div className="tool-grid">
              {TOOLS.map((t) => (
                <button type="button" key={t.kind} className="tool-pick" onClick={() => makeTool(t.kind)} disabled={!!pending && !pending.error}>
                  <span>{t.label}</span><span className="small muted">{t.hint}</span>
                </button>
              ))}
            </div>
          </div>
        )}
        {!creating && chips.length > 0 && (
          <div className="suggestions" aria-label="Suggested next questions">
            {chips.map((c) => (
              <button type="button" key={c.text} className={`suggestion ${c.kind}`} onClick={() => pick(c)}>
                {c.kind === 'quiz' ? '✎ ' : ''}{c.text}
              </button>
            ))}
          </div>
        )}
        {hint && <p className="small warn">{hint}</p>}
        {files.length > 0 && <AttachmentChips names={files.map((f) => f.file.name)} previews={files.map((f) => f.preview)} onRemove={remove} />}
        <textarea
          ref={input}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          rows={2}
          placeholder={files.length ? "Add a note, or just send: we'll walk you through it step by step" : 'Ask about your course, or snap a practice problem…'}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
        />
        <div className="row between">
          <div className="row">
            <button type="button" className="ghost" onClick={() => picker.current?.click()} title="Attach files" aria-label="Attach files">📎<span className="lbl"> Attach</span></button>
            <button type="button" className="ghost camera" onClick={() => camera.current?.click()} title="Take a photo" aria-label="Take a photo">📷<span className="lbl"> Photo</span></button>
            <button type="button" className="ghost" onClick={() => { setToolTopic(q.trim().length < 80 ? q.trim() : ''); setCreating(creating ? null : 'menu') }}
              aria-expanded={!!creating} title="Flashcards, cheat sheet, mock exam, concept map">✦ Create</button>
          </div>
          <button type="submit" disabled={!!pending && !pending.error || (!q.trim() && !files.length)}>Send</button>
        </div>
        <input ref={picker} type="file" multiple accept={ACCEPT} hidden onChange={(e) => { add(e.target.files); e.target.value = '' }} />
        <input ref={camera} type="file" accept="image/*" capture="environment" hidden onChange={(e) => { add(e.target.files); e.target.value = '' }} />
      </form>
    </div>
  )
}

function Welcome({ courseId, courseName, docCount }: { courseId: number; courseName: string; docCount: number | null }) {
  // Day one: before anything has been learned about the student, the diagnostic shows their weak topics.
  const [diag, setDiag] = useState<Diagnostic | null | undefined>(undefined)
  useEffect(() => {
    if (docCount) api.diagnostic(courseId).then(setDiag).catch(() => {})
  }, [courseId, docCount])
  if (docCount === null) return null
  const materials = <Link to={`/courses/${courseId}/materials`} className="inline-link">Materials</Link>
  const practice = <Link to={`/courses/${courseId}/practice`} className="inline-link">Practice</Link>
  return (
    <div className="bubble tutor welcome">
      {docCount === 0 ? (
        <>
          <p><strong>Welcome to {courseName}!</strong></p>
          <p>To begin, upload your course materials (lecture slides, notes, PDFs) in {materials}.</p>
          <p className="muted small">Once they're in, I can answer questions with page references, walk you through a practice problem you're stuck on step by step, and quiz you in {practice}.</p>
        </>
      ) : (
        <>
          <p><strong>{courseName}</strong> · {docCount} {docCount === 1 ? 'file' : 'files'} in {materials}</p>
          <p className="muted small">Ask me anything about them. Stuck on a practice problem? Snap it and I'll walk you through it. Or get quizzed in {practice}.</p>
          {diag === null && (
            <p className="diag-cta">
              <Link className="button-link" to={`/courses/${courseId}/practice?mode=diagnostic`}>Find my weak spots</Link>
              <span className="small muted"> About 10 quick questions across the course, then a list of topics to work on first.</span>
            </p>
          )}
          {diag && !diag.finished && (
            <p className="small"><Link className="inline-link" to={`/courses/${courseId}/practice?mode=diagnostic`}>
              Finish your diagnostic</Link> ({diag.answered} of {diag.total} answered)</p>
          )}
        </>
      )}
    </div>
  )
}

function AttachmentChips({ names, previews, onRemove }: { names: string[]; previews?: (string | undefined)[]; onRemove?: (i: number) => void }) {
  return (
    <div className="attachments">
      {names.map((name, i) => (
        <span key={i} className="attachment">
          {previews?.[i] ? <img src={previews[i]} alt="" /> : <span className="ext">{name.split('.').pop()?.toUpperCase()}</span>}
          <span className="name">{name}</span>
          {onRemove && <button type="button" className="x" onClick={() => onRemove(i)} aria-label={`Remove ${name}`}>×</button>}
        </span>
      ))}
    </div>
  )
}

/** A problem, taught one step at a time: the hint first, then each step on request, or the whole solution.
 * Slides are shown once the full solution is, so a diagram doesn't give the answer away early. */
function StepByStep({ steps, visuals, pacing, onLog }: {
  steps: string[]; visuals: Citation[]; pacing: 'guided' | 'brisk'; onLog: (e: LearningEvent[]) => void
}) {
  // Hint first, always. A student who usually wants the whole solution sees the first step with it.
  const [shown, setShown] = useState(pacing === 'brisk' ? Math.min(2, steps.length) : 1)
  const all = shown >= steps.length
  const reveal = (n: number) => {
    onLog([{ kind: 'steps', detail: n >= steps.length ? 'all' : 'next' }])
    setShown(n)
  }
  return (
    <div className="steps">
      {steps.slice(0, shown).map((s, i) => (
        <div key={i} className="step">
          <span className="step-label small muted">{i === 0 ? 'Hint' : `Step ${i} of ${steps.length - 1}`}</span>
          <AnswerWithFigures text={s} visuals={all ? visuals : []} render={(t) => <Md>{t}</Md>} />
        </div>
      ))}
      {!all ? (
        <div className="row step-actions">
          <button type="button" className="ghost small-btn" onClick={() => reveal(shown + 1)}>
            {shown === 1 ? 'Show the first step' : 'Show the next step'}
          </button>
          <button type="button" className="link-btn" onClick={() => reveal(steps.length)}>Show the full solution</button>
        </div>
      ) : <MessageActions text={steps.join('\n\n')} onFeedback={(detail) => onLog([{ kind: 'feedback', detail }])} />}
    </div>
  )
}

const FEEDBACK: { detail: string; label: string }[] = [
  { detail: 'too_long', label: 'Too long' },
  { detail: 'too_short', label: 'Too short' },
  { detail: 'more_examples', label: 'Needs an example' },
  { detail: 'simpler', label: 'Too complicated' },
]

/** Copy under each answer, like other AI chats, and quick feedback that tunes how future answers are written.
 *  Slide markers are dropped from the copied text. */
function MessageActions({ text, onFeedback }: { text: string; onFeedback: (detail: string) => void }) {
  const [copied, setCopied] = useState(false)
  const [rated, setRated] = useState<'' | 'up' | 'down' | 'sent'>('')
  const plain = text.replace(/^\[\[figure:[^\]]+\]\]$/gm, '').replace(/\n{3,}/g, '\n\n').trim()
  const give = (detail: string) => {
    onFeedback(detail)
    setRated(detail === 'helpful' ? 'up' : 'sent')
  }
  return (
    <div className="msg-actions">
      <button type="button" onClick={async () => { if (await copy(plain)) { setCopied(true); setTimeout(() => setCopied(false), 1500) } }}>
        {copied ? '✓ Copied' : 'Copy'}
      </button>
      {rated === '' && <>
        <button type="button" onClick={() => give('helpful')} title="Helpful" aria-label="Helpful">👍</button>
        <button type="button" onClick={() => setRated('down')} title="Not quite right for me" aria-label="Not helpful">👎</button>
      </>}
      {rated === 'down' && <span className="feedback-pick">
        {FEEDBACK.map((f) => <button type="button" key={f.detail} onClick={() => give(f.detail)}>{f.label}</button>)}
      </span>}
      {(rated === 'up' || rated === 'sent') && (
        <span className="small muted">{rated === 'up' ? 'Thanks!' : <>Thanks, I'll adjust. <Link to="/learning" className="inline-link">How you learn</Link></>}</span>
      )}
    </div>
  )
}
