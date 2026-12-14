import type { StudyItem } from '../api'

/** Copy / download for things made with Create: plain text or Markdown to copy, files to download. */

const safe = (s: string) => s.replace(/[\\/:*?"<>|]+/g, '-').replace(/\s+/g, ' ').trim().slice(0, 80) || 'StudyAI'

export function asText(item: StudyItem): string {
  switch (item.kind) {
    case 'cheatsheet':
      return `# ${item.title}\n\n${item.markdown ?? ''}\n`
    case 'flashcards':
      return (item.cards ?? []).map((c, i) => `${i + 1}. ${c.front}\n   ${c.back}`).join('\n\n') + '\n'
    case 'exam': {
      const qs = item.questions ?? []
      const body = qs.map((q, i) => {
        const opts = q.options ? '\n' + q.options.map((o, j) => `   ${'abcd'[j]}) ${o}`).join('\n') : ''
        return `${i + 1}. ${q.prompt}${opts}`
      }).join('\n\n')
      const key = item.submitted
        ? '\n\n## Answer key\n\n' + qs.map((q, i) => `${i + 1}. ${q.answer ?? ''}`).join('\n')
        : ''
      return `# ${item.title}\n\n${body}${key}\n`
    }
    case 'conceptmap': {
      const name = Object.fromEntries((item.nodes ?? []).map((n) => [n.id, n.label]))
      const ideas = (item.nodes ?? []).map((n) => `- **${n.label}**: ${n.summary}`).join('\n')
      const links = (item.edges ?? []).map((e) => `- ${name[e.from]} → ${e.label} → ${name[e.to]}`).join('\n')
      return `# ${item.title}\n\n## Ideas\n${ideas}\n\n## How they connect\n${links}\n`
    }
  }
}

export async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // Older browsers / non-secure origins: fall back to a hidden textarea.
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok
  }
}

export function download(name: string, content: Blob | string, type = 'text/plain') {
  const blob = typeof content === 'string' ? new Blob([content], { type: `${type};charset=utf-8` }) : content
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const fileName = (item: StudyItem, ext: string) => `${safe(item.title)}.${ext}`

/** Flashcards as CSV: imports straight into Anki or Quizlet (front, back). */
export function cardsCsv(item: StudyItem): string {
  const cell = (s: string) => `"${s.replace(/"/g, '""')}"`
  return (item.cards ?? []).map((c) => `${cell(c.front)},${cell(c.back)}`).join('\r\n') + '\r\n'
}

/** PDF through the browser's own PDF writer: crisp, selectable text with the math and tables intact.
 *  Only the item's print layout is shown, and the document title becomes the suggested file name. */
export function savePdf(item: StudyItem) {
  const title = document.title
  document.title = safe(item.title)
  document.body.classList.add('printing')
  const done = () => {
    document.body.classList.remove('printing')
    document.title = title
    window.removeEventListener('afterprint', done)
  }
  window.addEventListener('afterprint', done)
  window.print()
  setTimeout(done, 1500)  // some mobile browsers never fire afterprint
}

/** The concept map as a PNG, with the theme's colours baked in (CSS variables don't survive export). */
export async function mapPng(svg: SVGSVGElement, item: StudyItem) {
  const clone = svg.cloneNode(true) as SVGSVGElement
  const src = svg.querySelectorAll('*')
  const dst = clone.querySelectorAll('*')
  src.forEach((el, i) => {
    const cs = getComputedStyle(el)
    const d = dst[i] as SVGElement
    for (const p of ['fill', 'stroke', 'stroke-width', 'opacity', 'font-size', 'font-weight', 'font-family'])
      d.style.setProperty(p, cs.getPropertyValue(p))
  })
  const w = svg.width.baseVal.value, h = svg.height.baseVal.value
  const bg = getComputedStyle(svg.parentElement!).backgroundColor || '#fff'
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  const data = new XMLSerializer().serializeToString(clone)
  const img = new Image()
  img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(data)
  await img.decode()
  const scale = 2
  const canvas = document.createElement('canvas')
  canvas.width = w * scale
  canvas.height = h * scale
  const ctx = canvas.getContext('2d')!
  ctx.fillStyle = bg
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.scale(scale, scale)
  ctx.drawImage(img, 0, 0)
  canvas.toBlob((b) => b && download(fileName(item, 'png'), b), 'image/png')
}
