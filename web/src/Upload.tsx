import { useEffect, useRef, useState } from 'react'
import { transcribe } from './api'
import type { TranscribeResult } from './types'

function PhotoInput({ label, hint, file, onFile }: {
  label: string
  hint: string
  file: File | null
  onFile: (f: File | null) => void
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [dropError, setDropError] = useState(false)
  const imgRef = useRef<HTMLImageElement>(null)

  // thumbnail of the chosen file, set straight on the <img>; the object URL is revoked on change/unmount
  useEffect(() => {
    if (!file || !imgRef.current) return
    const url = URL.createObjectURL(file)
    imgRef.current.src = url
    return () => URL.revokeObjectURL(url)
  }, [file])

  function remove() {
    if (inputRef.current) inputRef.current.value = '' // so picking the same file again fires onChange
    setDropError(false)
    onFile(null)
  }

  function over(e: React.DragEvent) {
    e.preventDefault()
    e.stopPropagation() // handled here, so the window-level guard in Upload ignores it
    setDragging(true)
  }

  function leave(e: React.DragEvent) {
    // moving onto a child element also fires dragleave; only clear when we really left the box
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false)
  }

  function drop(e: React.DragEvent) {
    e.preventDefault()
    e.stopPropagation()
    setDragging(false)
    const image = Array.from(e.dataTransfer.files).find((f) => f.type.startsWith('image/'))
    if (!image) {
      setDropError(true)
      return
    }
    setDropError(false)
    if (inputRef.current) inputRef.current.value = '' // a stale earlier pick must not linger
    onFile(image)
  }

  return (
    <div
      onDragEnter={over}
      onDragOver={over}
      onDragLeave={leave}
      onDrop={drop}
      className={`rounded-xl border-2 border-dashed p-4 ${
        dragging ? 'border-pencil bg-warnbg' : 'border-rule bg-card hover:border-pencil/60'
      }`}
    >
      <label className="block cursor-pointer">
        <span className="block font-medium">{label}</span>
        <span className="block text-sm text-muted">
          {file ? 'Tap to choose a different photo' : `${hint}, or drop one here`}
        </span>
        {/* capture="environment" opens the phone's back camera directly */}
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          capture="environment"
          className={file ? 'sr-only' : 'mt-2 block w-full text-sm'}
          onChange={(e) => {
            const f = e.target.files?.[0] ?? null
            if (f) setDropError(false)
            onFile(f)
          }}
        />
      </label>
      {file && (
        <div className="mt-3 flex items-center gap-3">
          <img ref={imgRef} alt="" className="h-14 w-14 rounded-lg object-cover ring-1 ring-rule" />
          <span className="min-w-0 flex-1 truncate text-sm text-muted">{file.name}</span>
          <button
            type="button"
            onClick={remove}
            aria-label={`Remove ${label.replace(/^\d+\.\s*/, '').replace(/^Photo of (the |your )?/i, '')} photo`}
            className="rounded-lg px-3 py-1 text-sm text-pencil ring-1 ring-rule hover:bg-warnbg"
          >
            Remove
          </button>
        </div>
      )}
      {dropError && <p className="mt-2 text-sm text-pencil">Please drop an image file</p>}
    </div>
  )
}

export default function Upload({ onDone }: { onDone: (r: TranscribeResult) => void }) {
  const [attempt, setAttempt] = useState<File | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // a file dropped just outside a box would make the browser navigate to it; boxes stop their own events
  useEffect(() => {
    const stop = (e: DragEvent) => e.preventDefault()
    window.addEventListener('dragover', stop)
    window.addEventListener('drop', stop)
    return () => {
      window.removeEventListener('dragover', stop)
      window.removeEventListener('drop', stop)
    }
  }, [])

  const ready = attempt !== null && !loading

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!attempt) return
    setLoading(true)
    setError(null)
    try {
      onDone(await transcribe(attempt))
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
        label="Photo of your work"
        hint="Write the question at the top of the page, then your working. Tap to take or choose a photo"
        file={attempt}
        onFile={setAttempt}
      />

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
