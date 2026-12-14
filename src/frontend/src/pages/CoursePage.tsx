import { useEffect, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router'
import { api, type Course } from '../api'
import CourseMenu from '../components/CourseMenu'
import { coursesChanged, TABS, type TabKey } from '../nav'
import BankTab from './course/BankTab'
import ChatTab from './course/ChatTab'
import LibraryTab from './course/LibraryTab'
import MaterialsTab from './course/MaterialsTab'
import PracticeTab from './course/PracticeTab'
import ProgressTab from './course/ProgressTab'


export default function CoursePage() {
  const id = Number(useParams().id)
  const segment = useLocation().pathname.split('/')[3] as TabKey | undefined
  const tab: TabKey = TABS.some((t) => t.key === segment) ? segment! : 'chat'
  const [course, setCourse] = useState<Course | null>(null)
  const [error, setError] = useState('')
  const navigate = useNavigate()
  // "Teach me about X" from the Library: switch to Chat and ask it there.
  const [ask, setAsk] = useState<{ text: string; n: number } | null>(null)
  const askInChat = (text: string) => {
    setAsk((a) => ({ text, n: (a?.n ?? 0) + 1 }))
    navigate(`/courses/${id}/chat`)
  }

  useEffect(() => {
    api.course(id).then(setCourse).catch((e) => setError(e.message))
  }, [id])

  if (error) return <p className="error">{error}</p>
  if (!course) return <p className="muted">Loading…</p>

  // Every tab stays mounted (just hidden), so a half-typed answer, the chat, or a graded question
  // is still there when you come back to it.
  const panel = (key: TabKey, el: React.ReactNode) => <div hidden={tab !== key} className="tab-panel">{el}</div>
  return (
    <section>
      <div className="row between course-head">
        <div>
          <h1>{course.name}</h1>
          <p className="crumb muted small">{TABS.find((t) => t.key === tab)!.label}</p>
        </div>
        <CourseMenu
          course={course}
          onRenamed={(c) => { setCourse((old) => ({ ...old!, name: c.name })); coursesChanged() }}
          onDeleted={() => { coursesChanged(); navigate('/', { replace: true }) }}
        />
      </div>
      {panel('chat', <ChatTab courseId={id} courseName={course.name} active={tab === 'chat'} ask={ask} />)}
      {panel('practice', <PracticeTab courseId={id} active={tab === 'practice'} />)}
      {panel('library', <LibraryTab courseId={id} active={tab === 'library'} onAsk={askInChat} />)}
      {panel('progress', <ProgressTab courseId={id} active={tab === 'progress'} />)}
      {panel('materials', <MaterialsTab courseId={id} active={tab === 'materials'} />)}
      {panel('questions', <BankTab courseId={id} active={tab === 'questions'} />)}
    </section>
  )
}
