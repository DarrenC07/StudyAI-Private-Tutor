import { useEffect, useState } from 'react'

/** Floating ↑ / ↓ buttons for long pages (the chat, a long cheat sheet or exam).
 *  Scrolls the window, or a given scrolling element. Each arrow shows only when it would do something. */
export default function ScrollJump({ target, bottom = 170 }: { target?: HTMLElement | null; bottom?: number }) {
  const [state, setState] = useState({ up: false, down: false })
  useEffect(() => {
    const el = target ?? document.scrollingElement ?? document.documentElement
    const src: HTMLElement | Window = target ?? window
    const check = () => {
      const top = el.scrollTop
      const left = el.scrollHeight - el.clientHeight - top
      setState({ up: top > 300, down: left > 300 })
    }
    check()
    src.addEventListener('scroll', check, { passive: true })
    window.addEventListener('resize', check)
    const obs = new ResizeObserver(check)  // content grows as answers arrive
    obs.observe(target ?? document.body)
    if (target?.firstElementChild) obs.observe(target.firstElementChild)
    return () => {
      src.removeEventListener('scroll', check)
      window.removeEventListener('resize', check)
      obs.disconnect()
    }
  }, [target])
  const go = (where: 'top' | 'bottom') => {
    const el = target ?? document.scrollingElement ?? document.documentElement
    el.scrollTo({ top: where === 'top' ? 0 : el.scrollHeight, behavior: 'smooth' })
  }
  if (!state.up && !state.down) return null
  return (
    <div className="scroll-jump" style={{ bottom }} aria-label="Jump">
      {state.up && <button type="button" onClick={() => go('top')} aria-label="Jump to top" title="Jump to top">↑</button>}
      {state.down && <button type="button" onClick={() => go('bottom')} aria-label="Jump to bottom" title="Jump to bottom">↓</button>}
    </div>
  )
}
