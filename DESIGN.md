# StudyAI design: "ink on paper"

The live tokens are the CSS variables at the top of `src/frontend/src/index.css`.
Restyle through those variables; never hard-code colours in components. If this
file and index.css disagree, index.css is what ships: update this file.

## Feeling
Calm, focused, like a good notebook. The student is stressed before an exam;
the interface should lower that, not add to it. Content (their material,
the question, the explanation) is the hero; chrome stays quiet.

## Principles
1. **Ink on exam paper.** Cool off-white page, near-black ink, ink-green for
   actions. Highlighter yellow is the only loud accent: it marks "you are
   here" (the active sidebar section) and things due today. Nothing else.
2. **Type does the work.** Hierarchy comes from size, weight and spacing,
   not boxes, shadows or colour blocks. No all-caps labels.
3. **Citations are first-class.** Page citations are always visible and
   tappable, styled like footnote marks.
4. **Progress is honest.** Mastery and readiness use plain numbers and simple
   bars. No confetti, streak guilt or fake urgency.
5. **One task per screen on phone.** Practice, review and diagnostic screens
   show one question at a time with a clear next step.
6. **Dark mode is "chalk on slate"**, not inverted paper: same hierarchy,
   reduced contrast for long sessions. It follows the system setting
   (`prefers-color-scheme`).

## Tokens
| Token | CSS variable | Light | Dark |
|---|---|---|---|
| page | `--bg` | #f4f5f1 | #111714 |
| panel (raised surface) | `--panel` | #ffffff | #19201c |
| sunk (sidebar, code, wells) | `--sunk` | #ebede6 | #0d1210 |
| ink | `--fg` | #1a2129 | #e3e9e5 |
| ink-muted | `--muted` | #5b6670 | #97a29c |
| rule (lines) | `--line` / `--line-strong` | #dde0d8 / #c6cbc1 | #29322d / #3a4540 |
| action (ink green) | `--accent` / `--accent-hover` | #1f5c4d / #174a3e | #7cc9ae / #98d8c1 |
| highlighter (the one accent) | `--hl` / `--hl-ink` | #f7dc55 / #2a2405 | #e5c84c / #1d1a06 |
| correct | `--ok` / `--ok-bg` | #2b7a4b / #e7f2ea | #6fcb8f / #14281b |
| incorrect | `--bad` / `--bad-bg` | #b3261e / #fbebe9 | #f2867c / #33191a |
| partly right | `--mid` / `--mid-bg` | #8a6100 / #fbf1d4 | #e6c25c / #2d2612 |

- Body font: Hanken Grotesk (variable, `--font`) · Display font: Bricolage
  Grotesque (variable, `--font-head`; h1–h3, brand, readiness number). Both
  self-hosted via @fontsource. Atkinson Hyperlegible was tried and rejected:
  its slashed zeros make course numbers look like code.
- Mono (code/math): no custom mono font; inline code uses the browser
  monospace on `--sunk`. Math renders with KaTeX.
- Base size 16px (never smaller than 15px on phone), line height 1.55.
- Spacing in use: 4 / 6 / 8 / 10 / 12 / 16 / 28px (no formal scale yet;
  prefer these values). Radii: `--r-sm` 8px, `--r` 12px, `--r-lg` 18px.
- Shadows: `--shadow` for cards, `--shadow-pop` for menus and popovers only.

## Components
- Buttons: one primary (ink green, min-height 44px) per screen; others are
  text or outline.
- Cards: for library items and course tiles; otherwise separate by space or
  a thin rule.
- Tutor answers: no box around them, only a left rule.
- Sidebar: course switcher, sections, profile and settings at the bottom, on
  `--sunk`; becomes a drawer on phones. Active section gets the highlighter.
- Mastery bar: thin, ink-coloured, weakest concepts listed first.
- Diagrams and slide images: full width, with their citation underneath.

## Accessibility
- WCAG AA contrast in both themes. Correct/incorrect never by colour alone
  (add icon or text). All tap targets ≥ 44px. Respect reduced motion
  (index.css already shortens animations under `prefers-reduced-motion`).
