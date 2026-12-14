import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { api, type Course } from '../api'
import CourseMenu from '../components/CourseMenu'
import { useDraft } from '../drafts'
import { coursesChanged } from '../nav'

export default function CoursesPage() {
  const [courses, setCourses] = useState<Course[] | null>(null)
  const [name, setName, clearName] = useDraft('new-course')
  const navigate = useNavigate()
  const [error, setError] = useState('')

  const load = () => api.courses().then(setCourses).catch((e) => setError(e.message))
  useEffect(() => {
    load()
  }, [])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    try {
      const c = await api.createCourse(name)
      clearName()
      coursesChanged()
      navigate(`/courses/${c.id}`)  // straight into the new course's chat
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <section>
      <h1>Your courses</h1>
      {error && <p className="error">{error} <Link to="/settings">Check settings</Link></p>}
      <form onSubmit={create} className="row">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="New course, e.g. CS 2110" />
        <button type="submit">Add</button>
      </form>
      {courses?.length === 0 && <p className="muted">No courses yet. Add one to get started.</p>}
      <ul className="cards">
        {courses?.map((c) => (
          <li key={c.id} className="course-item">
            <Link to={`/courses/${c.id}`} className="card">
              <strong>{c.name}</strong>
              <span className="muted">
                {c.documents ?? 0} {c.documents === 1 ? 'file' : 'files'} · {c.questions ?? 0} {c.questions === 1 ? 'question' : 'questions'}
                {c.due ? <> · <b className="due">{c.due} due</b></> : null}
              </span>
            </Link>
            <CourseMenu
              course={c}
              onRenamed={(r) => { setCourses((cs) => cs!.map((x) => (x.id === r.id ? { ...x, name: r.name } : x))); coursesChanged() }}
              onDeleted={() => { setCourses((cs) => cs!.filter((x) => x.id !== c.id)); coursesChanged() }}
            />
          </li>
        ))}
      </ul>
    </section>
  )
}
