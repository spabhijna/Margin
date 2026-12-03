import { useRef, useState } from 'react'
import { confirmLines, imageUrl } from './api'
import Tex from './Tex'
import type { Language, Line, TranscribeResult } from './types'
import { LANGUAGES, LOW_CONFIDENCE } from './types'

type BBox = Line['bbox']

/**
 * A thumbnail of one line, cut out of the full photo with CSS only (no extra request).
 * The element has the crop's aspect ratio; the photo is scaled so the bbox fills it exactly.
 */
function Crop({ src, bbox, natural }: { src: string; bbox: BBox; natural: [number, number] | null }) {
  if (!bbox) return null
  const [x, y, w, h] = bbox
  const [nw, nh] = natural ?? [4, 3]
  return (
    <div
      className="w-full rounded border border-rule bg-no-repeat"
      style={{
        aspectRatio: `${Math.max(w * nw, 1)} / ${Math.max(h * nh, 1)}`,
        backgroundImage: `url(${src})`,
        backgroundSize: `${100 / Math.max(w, 0.01)}% ${100 / Math.max(h, 0.01)}%`,
        // background-position % is relative to the leftover space, hence x / (1 - w)
        backgroundPosition: `${w < 1 ? (x / (1 - w)) * 100 : 0}% ${h < 1 ? (y / (1 - h)) * 100 : 0}%`,
      }}
    />
  )
}

export default function Confirm({ result, language, onLanguage, onConfirmed, imageVersion = 0, heading }: {
  result: TranscribeResult
  language: Language
  onLanguage: (l: Language) => void
  onConfirmed: (lines: Line[]) => void
  imageVersion?: number // bump after a re-upload so the new photo is fetched
  heading?: string
}) {
  const { session_id } = result
  const src = imageUrl(session_id, imageVersion)
  const [question, setQuestion] = useState(result.transcription.question_text)
  const [lines, setLines] = useState<Line[]>(result.transcription.lines)
  const [active, setActive] = useState<number | null>(null)
  const [editing, setEditing] = useState<number | null>(null)
  const [natural, setNatural] = useState<[number, number] | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const rowRefs = useRef<Record<number, HTMLLIElement | null>>({})

  function update(no: number, patch: Partial<Line>) {
    // A line the student edited is one they have looked at, so it is no longer "uncertain".
    setLines((ls) => ls.map((l) => (l.line_no === no ? { ...l, ...patch, confidence: 1 } : l)))
  }

  function remove(no: number) {
    setLines((ls) => ls.filter((l) => l.line_no !== no))
    setActive(null)
    setEditing(null)
  }

  function select(no: number, scroll: boolean) {
    setActive(no)
    if (scroll) rowRefs.current[no]?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }

  async function submit() {
    setSaving(true)
    setError(null)
    try {
      // Renumber 1..n so removed stray marks leave no gaps
      const renumbered = lines.map((l, i) => ({ ...l, line_no: i + 1 }))
      await confirmLines(session_id, question, renumbered)
      onConfirmed(renumbered)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong')
      setSaving(false)
    }
  }

  const noQuestion = question.trim() === ''
  const uncertain = lines.filter((l) => l.confidence < LOW_CONFIDENCE).length

  return (
    <div className="mx-auto max-w-6xl space-y-5 px-4 py-8">
      <header>
        <h1 className="font-serif text-3xl">{heading ?? 'Did I read your work correctly?'}</h1>
        <p className="text-muted">
          Check each line against your notebook. Fix anything I misread — I must see exactly what you wrote,
          mistakes and all.
          {uncertain > 0 && (
            <span className="ml-1 font-medium text-warn">{uncertain} line(s) need a closer look.</span>
          )}
        </p>
      </header>

      {/* Only Gemini is trained to give line boxes; a fallback model's boxes may be off. */}
      {result.transcription.reader_model && !result.transcription.reader_model.startsWith('google') && (
        <p className="rounded-lg bg-warnbg p-2 text-sm text-warn">
          Read by a backup model ({result.transcription.reader_model}): the boxes around lines may be approximate.
        </p>
      )}

      <label className="flex items-center gap-2 text-sm text-muted">
        Tutor language
        <select value={language} onChange={(e) => onLanguage(e.target.value as Language)}
          className="rounded border border-rule bg-card p-1 text-ink">
          {LANGUAGES.map((l) => <option key={l}>{l}</option>)}
        </select>
      </label>

      <label className="block">
        <span className="text-sm font-medium text-muted">Question</span>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={2}
          placeholder="I couldn't find the question in your photo. Please type it here."
          className={`mt-1 w-full rounded-lg border p-3 outline-none focus:border-pencil ${
            noQuestion ? 'border-warn bg-warnbg' : 'border-rule bg-card'
          }`}
        />
      </label>

      <div className="grid gap-6 md:grid-cols-2">
        {/* Photo with a numbered box per line. Percent units keep boxes aligned at any size. */}
        <div className="relative h-fit self-start md:sticky md:top-4">
          <img
            src={src}
            alt="Your attempt"
            className="block w-full rounded-lg ring-1 ring-rule"
            onLoad={(e) => setNatural([e.currentTarget.naturalWidth, e.currentTarget.naturalHeight])}
          />
          {lines.map((l) => {
            if (!l.bbox) return null
            const [x, y, w, h] = l.bbox
            const low = l.confidence < LOW_CONFIDENCE
            const on = active === l.line_no
            return (
              <button
                key={l.line_no}
                type="button"
                aria-label={`Line ${l.line_no}`}
                onMouseEnter={() => select(l.line_no, false)}
                onMouseLeave={() => setActive(null)}
                onClick={() => select(l.line_no, true)}
                className={`absolute rounded-sm border-2 transition ${
                  on ? 'z-10 bg-pencil/20 border-pencil' : low ? 'border-warn/80' : 'border-pencil/40'
                }`}
                style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}
              >
                <span
                  className={`absolute -left-1 -top-3 rounded px-1 text-[11px] font-semibold text-white ${
                    low ? 'bg-warn' : 'bg-pencil'
                  }`}
                >
                  {l.line_no}
                </span>
              </button>
            )
          })}
        </div>

        <ol className="space-y-3">
          {lines.map((l) => {
            const low = l.confidence < LOW_CONFIDENCE
            const on = active === l.line_no
            const isEditing = editing === l.line_no
            return (
              <li
                key={l.line_no}
                ref={(el) => {
                  rowRefs.current[l.line_no] = el
                }}
                onMouseEnter={() => select(l.line_no, false)}
                onMouseLeave={() => setActive(null)}
                onClick={() => setActive(l.line_no)}
                className={`space-y-2 rounded-xl p-3 ring-1 transition ${
                  low ? 'bg-warnbg ring-warn/50' : 'bg-card ring-rule'
                } ${on ? 'outline outline-2 outline-pencil' : ''}`}
              >
                <div className="flex items-center justify-between text-sm">
                  <span className="font-semibold text-pencil">Line {l.line_no}</span>
                  {low && <span className="text-warn">Not sure I read this right</span>}
                  <span className="space-x-3">
                    <button
                      type="button"
                      onClick={() => setEditing(isEditing ? null : l.line_no)}
                      className="text-muted underline"
                    >
                      {isEditing ? 'Done' : 'Edit'}
                    </button>
                    <button
                      type="button"
                      onClick={() => remove(l.line_no)}
                      className="text-pencil underline"
                      title="Not a line of my work (a stray mark)"
                    >
                      Remove
                    </button>
                  </span>
                </div>
                <Crop src={src} bbox={l.bbox} natural={natural} />
                <div className="overflow-x-auto text-xl">
                  <Tex latex={l.latex} />
                </div>
                {isEditing && (
                  <div className="space-y-2 text-sm">
                    <label className="block">
                      <span className="text-muted">LaTeX (what's shown)</span>
                      <input
                        value={l.latex}
                        onChange={(e) => update(l.line_no, { latex: e.target.value })}
                        className="w-full rounded border border-rule bg-paper p-2 font-mono"
                      />
                    </label>
                    <label className="block">
                      <span className="text-muted">Plain text for the checker (use ** for powers)</span>
                      <input
                        value={l.sympy_expr ?? ''}
                        onChange={(e) => update(l.line_no, { sympy_expr: e.target.value || null })}
                        className="w-full rounded border border-rule bg-paper p-2 font-mono"
                      />
                    </label>
                  </div>
                )}
              </li>
            )
          })}
        </ol>
      </div>

      {error && <p className="rounded-lg bg-warnbg p-3 text-sm text-pencil">{error}</p>}
      <button
        type="button"
        onClick={submit}
        disabled={saving || lines.length === 0 || noQuestion}
        className="w-full rounded-xl bg-ink py-3 font-medium text-paper transition disabled:opacity-40 md:w-auto md:px-8"
      >
        {saving ? 'Saving…' : 'These are my lines'}
      </button>
      {noQuestion && <p className="text-sm text-warn">Type the question above to continue.</p>}
    </div>
  )
}
