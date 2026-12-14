import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, type About } from '../api'

/** Terms of use, privacy and copyright contact, in plain words. Public: linked from sign-in and Settings. */
export default function PrivacyPage({ standalone = false }: { standalone?: boolean }) {
  const [about, setAbout] = useState<About | null>(null)
  useEffect(() => { api.about().then(setAbout).catch(() => {}) }, [])
  const contact = about?.contact_email
    ? <a className="inline-link" href={`mailto:${about.contact_email}`}>{about.contact_email}</a>
    : 'the person who runs this StudyAI server'
  const ai = about?.ai_on_server
    ? 'The AI model runs on this server, so your material isn\'t sent to an outside AI company.'
    : `To answer you, your question, the relevant pages of your materials and any files you attach are sent to the AI
       provider${about?.ai_provider ? ` (${about.ai_provider})` : ''}. Their terms decide how long they keep it.`

  const body = (
    <section className="stack legal" id="terms">
      <h1>Terms &amp; privacy</h1>
      <p className="muted small">StudyAI is a personal study tool. This page says what that means for what you upload.</p>

      <h2>Using StudyAI</h2>
      <p>Only upload material you have the right to use for your own study, such as your course's slides and readings
        and your own notes. What you upload is private to your account: no other user can see it, and StudyAI doesn't
        share, sell or publish it. Answers come from an AI and can be wrong, so check anything important against your
        course material.</p>

      <h2>What we store</h2>
      <ul>
        <li>Your account: email, name, and picture if you sign in with Google or GitHub.</li>
        <li>The files you upload, and the text read from them.</li>
        <li>Your chats, questions and answers, review schedule, and the study tools you make.</li>
        <li>Which suggested prompts you tap or skip, so StudyAI can learn how <em>you</em> like to study. This stays with your
          account and is never combined with other people's.</li>
      </ul>

      <h2>Who else handles it</h2>
      <p>{ai} The server's host stores the data.</p>

      <h2>Deleting and downloading</h2>
      <p>Delete a document, a course or your whole account at any time (Settings → Your data). Deleting your account removes
        everything above, including uploaded files. Backups are kept for up to {about?.backup_days ?? 14} days, so deleted
        data is fully gone from them after that. You can also download all your data as a ZIP.</p>

      <h2>Copyright and contact</h2>
      <p>If you think something on StudyAI infringes your copyright, or you have a privacy question, contact {contact}.
        We'll remove infringing material promptly.</p>
      {standalone && <p><Link to="/" className="inline-link">Back to StudyAI</Link></p>}
    </section>
  )
  return standalone ? <main className="app">{body}</main> : body
}
