// Thin client for the FastAPI backend. The server URL lives in localStorage so the same build works locally,
// when deployed, and inside a future native wrapper. Signing in sets an HttpOnly session cookie, sent with
// every request; the app never sees the token.

export type Citation = { document_id: number; filename: string; page: number }
export type Course = { id: number; name: string; documents?: number; questions?: number; due?: number; exam_date?: string | null }
export type Doc = { id: number; filename: string; kind: string; page_count: number; empty_pages: number; warnings?: string[] }
export type Question = {
  id: number
  type: 'mcq' | 'short' | 'application' | 'flashcard'
  prompt: string
  options: string[] | null
  concept: string
  skill?: 'knowledge' | 'application' | ''
  citations: Citation[]
  flagged: boolean
  confidence: number
  answer?: string
  explanation?: string
  last_attempt?: LastAttempt
  needs_variant?: boolean  // missed last time: swap for a new question on the same concept before asking
  retry_of?: number        // this question retests the concept of a missed one
  reason?: 'due' | 'weak' | 'retest' | 'ahead'  // why it is in a Study now session
}

export type DiagnosticResult = { question_id: number; concept: string; score: number; filename: string; page: number | null; document_id?: number }
export type Diagnostic = {
  id: number
  created_at: string
  total: number
  answered: number
  finished: boolean
  finished_at: string | null
  score: number | null
  weak: DiagnosticResult[]
  strong: DiagnosticResult[]
  questions: Question[]  // still to answer
}
export type StudySession = {
  items: Question[]
  size: number
  days_left: number | null
  counts: { due: number; weak: number; retest: number; ahead: number }
  weak_concepts: string[]
}
export type ReadinessPoint = { date: string; readiness: number; concepts: number; mastered: number; practised: number }
export type Readiness = Omit<ReadinessPoint, 'date'> & {
  exam_date: string | null
  days_left: number | null
  trend: ReadinessPoint[]
  diagnostic: Pick<Diagnostic, 'id' | 'finished' | 'score' | 'answered' | 'total' | 'finished_at'> | null
}
export type AttemptResult = Question & {
  score: number
  correct: boolean
  feedback: string
  rating: string
  next_due: string
}

export type Mastery = {
  concept: string
  questions: number
  due: number
  attempts: number
  mastery: number | null
  last_practiced: string | null
}

export type ToolKind = 'flashcards' | 'cheatsheet' | 'exam' | 'conceptmap'
export type ExamResult = { score: number; results: Record<string, { score: number; feedback: string }>; answers: Record<string, string> }
export type StudyItem = {
  id: number
  course_id: number
  kind: ToolKind
  title: string
  topic: string
  created_at: string
  cards?: { id: number; front: string; back: string; citations: Citation[] }[]
  markdown?: string
  citations?: Citation[]
  nodes?: { id: string; label: string; summary: string; citations: Citation[] }[]
  edges?: { from: string; to: string; label: string }[]
  question_ids?: number[]
  questions?: Question[]
  minutes?: number
  submitted?: ExamResult | null
}
export type Suggestion = { text: string; kind: string; topic?: string }
export type SuggestionEvent = {
  event: 'shown' | 'clicked' | 'ignored' | 'typed_own'
  source: 'starter' | 'followup'
  kind?: string
  text?: string
  chat_message_id?: number | null
}
export type ChatMessage = {
  id: number
  question: string
  attachments: string[]
  answer: string
  citations: Citation[]
  visuals?: Citation[]
  suggestions?: Suggestion[]
  item?: { id: number; kind: ToolKind; title: string } | null
  notes: string[]
  /** A problem to solve: a hint, then steps, shown one at a time (answer holds them all). Empty otherwise. */
  steps?: string[]
  created_at?: string
}
/** What the Terms & privacy page shows (public). */
export type About = { contact_email: string; backup_days: number; ai_provider: string; ai_on_server: boolean }
export type User = { id: number; email: string; name: string; avatar_url: string; has_password: boolean; guest: boolean }
export type Providers = {
  password: boolean
  /** false: new accounts come through Google/GitHub only (the server can't confirm a typed email) */
  password_signup: boolean
  /** the server can send email: sign-ups are confirmed by a link, and "forgot password" works */
  email: boolean
  guests: boolean
  google: boolean
  github: boolean
}
/** Sign-up on a server that confirms emails: no account until the emailed link is opened. */
export type CheckEmail = { verify_sent: true; message: string }

/** How the tutor thinks you learn (learner.py on the server). */
export type Trait = {
  key: string
  label: string
  options: Record<string, string>
  value: string
  source: 'you' | 'learned' | 'default'
  learned: string
  reason: string
  evidence: number
}
export type PracticePlan = {
  level: number
  level_label: string
  knowledge_share: number
  format: string
  challenge: string
  recent_accuracy: number | null
  answered: number
  focus: { concept: string; reason: string }[]
  reasons: string[]
}
export type LearnerProfile = {
  enabled: boolean
  notes: string
  reset_at: string | null
  traits: Record<string, Trait>
  suggestion_rates: Record<string, number>
  kind_labels: Record<string, string>
  activity: { questions: number; suggestions_tapped: number; feedback: number; problems: number; tools_made: number; answers: number }
  courses: { course_id: number; name: string; plan: PracticePlan }[]
  prompt_preview: { chat: string; feedback: string; practice: string }
}
export type LearningEvent = {
  kind: 'feedback' | 'steps' | 'figure_open' | 'item_open' | 'item_export' | 'item_copy'
  detail?: string
  chat_message_id?: number | null
}

export type LastAttempt = { response: string; score: number; feedback: string; at: string; attempts: number }

export const settings = {
  get apiUrl() {
    return localStorage.getItem('apiUrl') ?? (import.meta.env.VITE_API_URL || '')
  },
  set apiUrl(v: string) {
    localStorage.setItem('apiUrl', v.replace(/\/$/, ''))
  },
}

/** Fired when the server says the session is gone (signed out elsewhere, or expired): the app shows sign-in. */
export const SIGNED_OUT = 'signed-out'

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  const res = await fetch(`${settings.apiUrl}/api${path}`, { ...init, headers, credentials: 'include' })
  if (res.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event(SIGNED_OUT))
  if (!res.ok) {
    let msg = res.statusText
    try {
      msg = (await res.json()).detail ?? msg
    } catch {
      /* not JSON */
    }
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

const json = (body: unknown) => ({ method: 'POST', body: JSON.stringify(body) })

export const api = {
  about: () => req<About>('/about'),
  health: () => req<{ status: string; provider: string; model: string }>('/health'),
  me: () => req<User>('/auth/me'),
  /** Use the app without an account: this browser's courses move into the account it signs up or in with later. */
  guest: () => req<User>('/auth/guest', { method: 'POST' }),
  providers: () => req<Providers>('/auth/providers'),
  login: (email: string, password: string) => req<User>('/auth/login', json({ email, password })),
  signup: (email: string, password: string, name: string) => req<User | CheckEmail>('/auth/signup', json({ email, password, name })),
  forgotPassword: (email: string) => req<void>('/auth/forgot', json({ email })),
  resetPassword: (token: string, password: string) => req<User>('/auth/reset', json({ token, password })),
  /** Everything StudyAI holds about you, as a ZIP download. */
  exportData: async () => {
    const res = await fetch(`${settings.apiUrl}/api/auth/me/export`, { credentials: 'include' })
    if (!res.ok) throw new Error(res.statusText)
    const url = URL.createObjectURL(await res.blob())
    const a = Object.assign(document.createElement('a'), { href: url, download: 'studyai-export.zip' })
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 10_000)
  },
  deleteAccount: (password: string, confirm_email: string) => req<void>('/auth/me/delete', json({ password, confirm_email })),
  logout: () => req<void>('/auth/logout', { method: 'POST' }),
  setPassword: (password: string, current: string) => req<void>('/auth/password', json({ password, current })),
  /** Where the Google / GitHub button goes: the server redirects to the provider and back. */
  oauthUrl: (provider: 'google' | 'github') => `${settings.apiUrl}/api/auth/${provider}/start`,
  courses: () => req<Course[]>('/courses'),
  createCourse: (name: string) => req<Course>('/courses', json({ name })),
  course: (id: number) => req<Course>(`/courses/${id}`),
  renameCourse: (id: number, name: string) => req<Course>(`/courses/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  /** A slide/page rendered as an image (PDFs only), as a blob: URL. */
  pageImage: async (documentId: number, page: number) => {
    const res = await fetch(`${settings.apiUrl}/api/documents/${documentId}/pages/${page}/image`, { credentials: 'include' })
    if (!res.ok) throw new Error(res.statusText)
    return URL.createObjectURL(await res.blob())
  },
  deleteCourse: (id: number) => req<void>(`/courses/${id}`, { method: 'DELETE' }),
  documents: (cid: number) => req<Doc[]>(`/courses/${cid}/documents`),
  upload: (cid: number, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<Doc>(`/courses/${cid}/documents`, { method: 'POST', body: fd })
  },
  deleteDocument: (id: number) => req<void>(`/documents/${id}`, { method: 'DELETE' }),
  page: (docId: number, page: number) => req<{ filename: string; page: number; text: string }>(`/documents/${docId}/pages/${page}`),
  askFiles: (cid: number, question: string, files: File[]) => {
    const fd = new FormData()
    fd.append('question', question)
    files.forEach((f) => fd.append('files', f))
    return req<ChatMessage>(`/courses/${cid}/ask-files`, { method: 'POST', body: fd })
  },
  ask: (cid: number, question: string) => req<ChatMessage>(`/courses/${cid}/ask`, json({ question })),
  chat: (cid: number) => req<ChatMessage[]>(`/courses/${cid}/chat`),
  makeTool: (cid: number, kind: ToolKind, topic: string) => req<ChatMessage>(`/courses/${cid}/tools`, json({ kind, topic })),
  studyItems: (cid: number) => req<{ id: number; kind: ToolKind; title: string; topic: string; created_at: string }[]>(`/courses/${cid}/study-items`),
  deleteStudyItem: (id: number) => req<void>(`/study-items/${id}`, { method: 'DELETE' }),
  studyItem: (id: number) => req<StudyItem>(`/study-items/${id}`),
  submitExam: (id: number, answers: Record<string, string>) => req<StudyItem>(`/study-items/${id}/submit`, json({ answers })),
  starters: (cid: number) => req<Suggestion[]>(`/courses/${cid}/starters`),
  logSuggestions: (cid: number, events: SuggestionEvent[]) =>
    req<void>(`/courses/${cid}/suggestion-events`, json({ events })).catch(() => {}),  // best effort
  clearChat: (cid: number) => req<void>(`/courses/${cid}/chat`, { method: 'DELETE' }),
  generate: (cid: number, opts: { topic?: string; document_id?: number; count?: number }) =>
    req<Question[]>(`/courses/${cid}/questions/generate`, json(opts)),
  questions: (cid: number) => req<Question[]>(`/courses/${cid}/questions`),
  due: (cid: number, concept?: string) =>
    req<Question[]>(`/courses/${cid}/review` + (concept ? `?drill=true&concept=${encodeURIComponent(concept)}` : '')),
  mastery: (cid: number) => req<Mastery[]>(`/courses/${cid}/mastery`),
  attempt: (qid: number, response: string, self_rating?: string) =>
    req<AttemptResult>(`/questions/${qid}/attempt`, json({ response, self_rating })),
  retry: (qid: number) => req<Question>(`/questions/${qid}/retry`, { method: 'POST' }),
  learnerProfile: () => req<LearnerProfile>('/learner-profile'),
  updateLearnerProfile: (body: { enabled?: boolean; overrides?: Record<string, string | null>; notes?: string }) =>
    req<LearnerProfile>('/learner-profile', { method: 'PATCH', body: JSON.stringify(body) }),
  resetLearnerProfile: () => req<LearnerProfile>('/learner-profile/reset', { method: 'POST' }),
  practicePlan: (cid: number) => req<PracticePlan>(`/courses/${cid}/practice-plan`),
  setExamDate: (cid: number, exam_date: string | null) =>
    req<{ exam_date: string | null; days_left: number | null }>(`/courses/${cid}/exam-date`, { method: 'PUT', body: JSON.stringify({ exam_date }) }),
  diagnostic: (cid: number) => req<Diagnostic | null>(`/courses/${cid}/diagnostic`),
  startDiagnostic: (cid: number) => req<Diagnostic>(`/courses/${cid}/diagnostic`, { method: 'POST' }),
  studyNow: (cid: number) => req<StudySession>(`/courses/${cid}/study-now`, { method: 'POST' }),
  readiness: (cid: number) => req<Readiness>(`/courses/${cid}/readiness`),
  /** Best effort: how you use answers, problems, slides and study tools (it shapes your learning profile). */
  logLearning: (cid: number, events: LearningEvent[]) =>
    req<void>(`/courses/${cid}/learning-events`, json({ events })).catch(() => {}),
  flag: (qid: number) => req<{ ok: boolean }>(`/questions/${qid}/flag`, { method: 'POST' }),
}
