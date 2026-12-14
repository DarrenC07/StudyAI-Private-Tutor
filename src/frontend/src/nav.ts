/** The course sections, shared by the sidebar and the course page. */
export const TABS = [
  { key: 'chat', label: 'Chat', icon: 'chat' },
  { key: 'practice', label: 'Practice', icon: 'practice' },
  { key: 'library', label: 'Library', icon: 'library' },
  { key: 'progress', label: 'Progress', icon: 'progress' },
  { key: 'materials', label: 'Materials', icon: 'materials' },
  { key: 'questions', label: 'Questions', icon: 'questions' },
] as const
export type TabKey = (typeof TABS)[number]['key']

/** Tell the sidebar the course list changed (created, renamed, deleted). */
export const coursesChanged = () => window.dispatchEvent(new Event('courses-changed'))
