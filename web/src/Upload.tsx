import { useState } from 'react'
import { transcribe } from './api'
import type { TranscribeResult } from './types'

function PhotoInput({ label, hint, file, onFile }: {
  label: string
  hint: string
  file: File | null
  onFile: (f: File | null) => void
}) {
  return (
    <label className="block cursor-pointer rounded-xl border-2 border-dashed border-rule bg-card p-4 hover:border-pencil/60">
      <span className="block font-medium">{label}</span>
      <span className="block text-sm text-muted">{file ? file.name : hint}</span>
      {/* capture="environment" opens the phone's back camera directly */}
      <input
        type="file"
        accept="image/*"
        capture="environment"
        className="mt-2 block w-full text-sm"
        onChange={(e) => onFile(e.target.files?.[0] ?? null)}
      />
    </label>
  )
}

export default function Upload({ onDone }: { onDone: (r: TranscribeResult) => void }) {
  const [attempt, setAttempt] = useState<File | null>(null)
  const [qImage, setQImage] = useState<File | null>(null)
  const [qText, setQText] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const hasQuestion = qImage !== null || qText.trim() !== ''
  const ready = attempt !== null && hasQuestion && !loading

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!attempt) return
    setLoading(true)
    setError(null)
    try {
      onDone(await transcribe(attempt, { image: qImage, text: qText }))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong')
      setLoading(false)
    }
  }

  return (
    <form onSubmit={submit} className="mx-auto max-w-xl space-y-5 px-4 py-10">
      <header>
        <h1 className="font-serif text-4xl">Margin</h1>
        <p className="mt-1 text-muted">
          Show me your working. I'll point at the line where things went sideways, and you'll fix it.
        </p>
      </header>

      <PhotoInput
        label="1. Photo of your handwritten attempt"
        hint="Take a clear photo with all your lines visible"
        file={attempt}
        onFile={setAttempt}
      />

      <div className="space-y-3 rounded-xl bg-card p-4 ring-1 ring-rule">
        <span className="block font-medium">2. The question</span>
        <PhotoInput label="Photo of the question" hint="Optional if you type it below" file={qImage} onFile={setQImage} />
        <textarea
          value={qText}
          onChange={(e) => setQText(e.target.value)}
          rows={3}
          placeholder="…or type the question here"
          className="w-full rounded-lg border border-rule bg-paper p-3 outline-none focus:border-pencil"
        />
      </div>

      {error && <p className="rounded-lg bg-warnbg p-3 text-sm text-pencil">{error}</p>}

      <button
        type="submit"
        disabled={!ready}
        className="w-full rounded-xl bg-ink py-3 font-medium text-paper transition disabled:opacity-40"
      >
        {loading ? 'Reading your handwriting… (can take ~15 s)' : 'Read my work'}
      </button>
    </form>
  )
}
