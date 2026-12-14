import 'katex/dist/katex.min.css'
import Markdown from 'react-markdown'
import rehypeKatex from 'rehype-katex'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'

/** Renders AI text: Markdown (with tables) plus LaTeX math ($x^2$, $$\sum$$), common in STEM course material. */
export default function Md({ children, inline = false }: { children: string; inline?: boolean }) {
  const md = (
    <Markdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]}
      components={inline ? { p: ({ children }) => <>{children}</> } : undefined}>
      {children}
    </Markdown>
  )
  return inline ? <span className="md">{md}</span> : <div className="md">{md}</div>
}
