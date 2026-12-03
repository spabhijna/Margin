import { useEffect, useRef, useState } from 'react'
import { analyze, imageUrl, recheck, reupload, turn } from './api'
import Confirm from './Confirm'
import type { TutorView } from './api'
import RichText from './RichText'
import type { Language, Line, TranscribeResult } from './types'
import { LANGUAGES } from './types'

interface Msg {
  role: 'tutor' | 'student'
  text: string
}

// What to prefill when the student rewrites: plain text they can edit.
// Debug material (leak reasons, diagnosis evidence, hidden-note-derived text) is for the builder and
// the demo video only: it is shown just when the URL has ?debug=1.
const DEBUG = new URLSearchParams(window.location.search).get('debug') === '1'

// The line as the student would type it. Never show them a checker form: `**` becomes `^`, and a case
// split that the reader gave as `x = 4 | x = -2` (or \text{ or } in LaTeX) is shown with the word "or".
const plain = (l: Line) => {
  const text = l.latex.replace(/\\text\{\s*([^}]*?)\s*\}/g, ' $1 ').replace(/\s+/g, ' ').trim()
  const raw = /[\\{}]/.test(text) && l.sympy_expr ? l.sympy_expr.replace(/\*\*/g, '^') : text
  return raw.replace(/\s*\|\s*/g, ' or ')
}

function Pill({ children, tone }: { children: React.ReactNode; tone: 'ok' | 'bad' | 'plain' }) {
  const cls = { ok: 'bg-emerald-100 text-emerald-800', bad: 'bg-red-100 text-pencil', plain: 'bg-rule/60 text-muted' }[tone]
  return <span className={`rounded-full px-2 py-0.5 text-xs ${cls}`}>{children}</span>
}

export default function Tutor({ sessionId, lines: initialLines, language, onLanguage }: {
  sessionId: string
  lines: Line[]
  language: Language
  onLanguage: (l: Language) => void
}) {
  const [view, setView] = useState<TutorView | null>(null)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [lines, setLines] = useState<Line[]>(initialLines) // mirrors the server's current lines
  const [text, setText] = useState('')
  const [rewriting, setRewriting] = useState(false)
  const [rewriteText, setRewriteText] = useState('')
  const [appendText, setAppendText] = useState('')
  const [pending, setPending] = useState<TranscribeResult | null>(null) // a re-uploaded photo awaiting confirmation
  const [imgVersion, setImgVersion] = useState(0)
  const fileInput = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const started = useRef(false) // StrictMode runs effects twice in dev; analyze costs LLM calls
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (started.current) return
    started.current = true
    run(analyze(sessionId, language), null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Braces matter: scrollIntoView returns a Promise in recent Chrome, and an effect must not return one.
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [msgs, busy])

  async function run(p: Promise<TutorView>, studentMsg: Msg | null, newLines?: string[]) {
    setBusy(true)
    setError(null)
    if (studentMsg) setMsgs((m) => [...m, studentMsg])
    try {
      const v = await p
      setView(v)
      setMsgs((m) => [...m, { role: 'tutor', text: v.reply }])
      if (newLines && view?.k_star) {
        const k = view.k_star
        setLines((ls) => [
          ...ls.filter((l) => l.line_no < k),
          ...newLines.filter((t) => t.trim()).map((t, i) => ({
            line_no: k + i, latex: t.trim(), sympy_expr: t.trim(), bbox: null, confidence: 1,
          })),
        ])
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  function send() {
    const message = text.trim()
    if (!message || busy) return
    setText('')
    run(turn(sessionId, { message, language }), { role: 'student', text: message })
  }

  function openRewrite() {
    const k = view?.k_star ?? 1
    setRewriteText(lines.filter((l) => l.line_no >= k).map(plain).join('\n'))
    setRewriting(true)
  }

  function sendRewrite() {
    const newLines = rewriteText.split('\n').filter((t) => t.trim())
    if (!newLines.length || busy) return
    setRewriting(false)
    run(turn(sessionId, { new_lines: newLines, language }),
      { role: 'student', text: `Rewrote from line ${view?.k_star}:\n${newLines.join('\n')}` }, newLines)
  }

  function sendAppend() {
    const added = appendText.split('\n').filter((t) => t.trim())
    if (!added.length || busy) return
    setAppendText('')
    const first = (lines[lines.length - 1]?.line_no ?? 0) + 1
    setLines((ls) => [...ls, ...added.map((t, i) => ({
      line_no: first + i, latex: t.trim(), sympy_expr: t.trim(), bbox: null, confidence: 1,
    }))])
    run(turn(sessionId, { append_lines: added, language }), { role: 'student', text: `Continued my work:\n${added.join('\n')}` })
  }

  async function onPhoto(file: File | undefined) {
    if (!file || busy) return
    setBusy(true)
    setError(null)
    try {
      setPending(await reupload(sessionId, file))
      setImgVersion((v) => v + 1)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  function photoConfirmed(newLines: Line[]) {
    setPending(null)
    setLines(newLines)
    run(recheck(sessionId), { role: 'student', text: 'I uploaded a new photo of my work.' })
  }

  const box = view?.bbox_of_k_star
  const done = view?.phase === 'done'
  const canRewrite = !!view && view.k_star !== null && view.phase !== 'transfer' && !done
  const canContinue = !!view && view.status === 'stuck' && view.phase !== 'transfer' && !done
  const canReupload = !!view && view.phase !== 'transfer' && !done

  // The chat state stays mounted in this component while the confirm screen is shown for the new photo.
  if (pending) {
    return <Confirm result={pending} language={language} onLanguage={onLanguage} onConfirmed={photoConfirmed}
      imageVersion={imgVersion} heading="Did I read your new photo correctly?" />
  }

  return (
    <div className="mx-auto max-w-6xl space-y-4 px-4 py-6">
      <header className="flex items-center justify-between">
        <h1 className="font-serif text-2xl">Margin</h1>
        <label className="flex items-center gap-2 text-sm text-muted">
          Language
          <select value={language} onChange={(e) => onLanguage(e.target.value as Language)}
            className="rounded border border-rule bg-card p-1 text-ink">
            {LANGUAGES.map((l) => <option key={l}>{l}</option>)}
          </select>
        </label>
      </header>

      <div className="grid gap-6 md:grid-cols-2">
        <div className="relative h-fit md:sticky md:top-4">
          <img src={imageUrl(sessionId, imgVersion)} alt="Your attempt" className="block w-full rounded-lg ring-1 ring-rule" />
          {box && (
            // A slightly oversized, slightly tilted, uneven ellipse: reads like a pencil circle.
            <div
              className="pointer-events-none absolute border-[3px] border-pencil transition-all duration-500"
              style={{
                left: `${(box[0] - 0.02) * 100}%`,
                top: `${(box[1] - box[3] * 0.35) * 100}%`,
                width: `${(box[2] + 0.04) * 100}%`,
                height: `${box[3] * 1.7 * 100}%`,
                borderRadius: '52% 48% 55% 45% / 58% 50% 50% 42%',
                transform: 'rotate(-1.5deg)',
              }}
            />
          )}
        </div>

        <div className="space-y-3">
          <div className="space-y-3">
            {msgs.map((m, i) => (
              <div key={i} className={m.role === 'tutor' ? 'flex' : 'flex justify-end'}>
                <div className={`max-w-[90%] whitespace-pre-wrap rounded-2xl p-3 ${
                  m.role === 'tutor' ? 'rounded-tl-sm bg-card text-lg ring-1 ring-rule' : 'rounded-tr-sm bg-ink/90 text-paper'}`}>
                  <RichText text={m.text} />
                </div>
              </div>
            ))}
            {busy && <div className="text-sm text-muted">Thinking…</div>}
            <div ref={bottom} />
          </div>

          {error && <p className="rounded-lg bg-warnbg p-3 text-sm text-pencil">{error}</p>}

          {view?.teacher_summary && (
            <div className="rounded-xl bg-emerald-50 p-4 ring-1 ring-emerald-200">
              <h2 className="font-serif text-lg">Note for your teacher</h2>
              <p className="mt-1 text-sm"><RichText text={view.teacher_summary} /></p>
            </div>
          )}

          {rewriting ? (
            <div className="space-y-2">
              <textarea value={rewriteText} onChange={(e) => setRewriteText(e.target.value)} rows={5}
                className="w-full rounded-lg border border-rule bg-card p-3 font-mono text-sm outline-none focus:border-pencil" />
              <div className="flex gap-2">
                <button onClick={sendRewrite} disabled={busy} className="rounded-xl bg-ink px-4 py-2 text-paper disabled:opacity-40">Submit my rewrite</button>
                <button onClick={() => setRewriting(false)} className="px-3 text-muted underline">Cancel</button>
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <div className="flex gap-2">
                <input value={text} onChange={(e) => setText(e.target.value)} disabled={busy || done || !view}
                  onKeyDown={(e) => e.key === 'Enter' && send()} placeholder={done ? 'Session finished' : 'Your reply…'}
                  className="flex-1 rounded-xl border border-rule bg-card p-3 outline-none focus:border-pencil disabled:opacity-60" />
                <button onClick={send} disabled={busy || done || !text.trim()} className="rounded-xl bg-ink px-5 text-paper disabled:opacity-40">Send</button>
              </div>
              {canContinue && (
                <div className="space-y-2 rounded-xl bg-card p-3 ring-1 ring-rule">
                  <label className="text-sm font-medium text-muted" htmlFor="continue-writing">Continue writing</label>
                  <textarea id="continue-writing" value={appendText} onChange={(e) => setAppendText(e.target.value)} rows={3}
                    placeholder="Write your next line (one per row)…"
                    className="w-full rounded-lg border border-rule bg-paper p-3 font-mono text-sm outline-none focus:border-pencil" />
                  <button onClick={sendAppend} disabled={busy || !appendText.trim()}
                    className="rounded-xl bg-ink px-4 py-2 text-paper disabled:opacity-40">Add to my work</button>
                </div>
              )}
              <div className="flex flex-wrap gap-4 text-sm">
                {canRewrite && (
                  <button onClick={openRewrite} disabled={busy} className="text-pencil underline disabled:opacity-40">
                    Rewrite from line {view?.k_star}
                  </button>
                )}
                {canReupload && (
                  <button onClick={() => fileInput.current?.click()} disabled={busy} className="text-pencil underline disabled:opacity-40">
                    Upload a new photo of my work
                  </button>
                )}
                <input ref={fileInput} type="file" accept="image/*" className="hidden" data-testid="reupload-input"
                  onChange={(e) => onPhoto(e.target.files?.[0])} />
              </div>
            </div>
          )}

          {view && DEBUG && (
            <>
              {view.debug.leak_log.length > 0 && (
                <div className="space-y-2">
                  {view.debug.leak_log.map((e, i) => (
                    <div key={i} className="rounded-xl border-2 border-pencil bg-red-50 p-3 text-sm">
                      <strong className="text-pencil">Leak guard blocked a message</strong>{' '}
                      <Pill tone="bad">{e.action}</Pill> <Pill tone="plain">{e.strategy}</Pill> <Pill tone="plain">turn {e.turn}</Pill>
                      <p className="mt-1 text-muted">{e.reason}</p>
                    </div>
                  ))}
                </div>
              )}
              <details className="rounded-xl bg-card p-3 text-sm ring-1 ring-rule">
                <summary className="cursor-pointer font-medium text-muted">Debug</summary>
                <ul className="mt-2 space-y-0.5 text-muted">
                  <li>phase: {view.phase} · status: {view.status ?? '-'} · first broken line: {view.k_star ?? '-'}</li>
                  <li>error type: {view.debug.error_type ?? '-'} · strategy: {view.debug.strategy ?? '-'} (attempts {view.debug.attempts_on_strategy}) · tried: {view.debug.strategies_tried.join(' → ') || '-'}</li>
                  <li>decision: {view.debug.decision_reason ?? '-'}</li>
                  {view.propagation_note && <li>{view.propagation_note}</li>}
                  <li>models: {Object.entries(view.debug.models).map(([k, v]) => `${k} ${v ?? '?'}`).join(' · ')}</li>
                </ul>
                <ul className="mt-2 space-y-1">
                  {view.debug.lines.map((l) => (
                    <li key={l.line_no} className="flex flex-wrap items-center gap-1">
                      <span className="w-14 font-semibold">Line {l.line_no}</span>
                      <Pill tone="plain">{l.relation}</Pill>
                      <Pill tone={l.verdict === 'ok' ? 'ok' : 'bad'}>{l.verdict}</Pill>
                      <Pill tone="plain">via {l.path}</Pill>
                    </li>
                  ))}
                </ul>
              </details>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
