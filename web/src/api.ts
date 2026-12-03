import type { Line, TranscribeResult } from './types'

async function fail(res: Response): Promise<never> {
  let detail = res.statusText
  try {
    const body = await res.json()
    if (typeof body.detail === 'string') detail = body.detail
  } catch {
    /* body was not JSON */
  }
  throw new Error(detail || `Request failed (${res.status})`)
}

export async function transcribe(
  attempt: File,
  question: { image: File | null; text: string },
): Promise<TranscribeResult> {
  const form = new FormData()
  form.append('attempt', attempt)
  if (question.image) form.append('question_image', question.image)
  if (question.text.trim()) form.append('question_text', question.text.trim())
  const res = await fetch('/api/transcribe', { method: 'POST', body: form })
  if (!res.ok) return fail(res)
  return res.json()
}

// `v` busts the browser cache when the student re-uploads a photo into the same session
export const imageUrl = (sessionId: string, v = 0) => `/api/sessions/${sessionId}/image?v=${v}`

export async function confirmLines(sessionId: string, questionText: string, lines: Line[]) {
  const res = await fetch(`/api/sessions/${sessionId}/lines`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question_text: questionText, lines }),
  })
  if (!res.ok) return fail(res)
  return res.json()
}

export interface TutorView {
  reply: string
  phase: 'ask_reasoning' | 'coaching' | 'transfer' | 'done'
  status: 'error' | 'stuck' | 'correct' | null
  k_star: number | null
  bbox_of_k_star: [number, number, number, number] | null
  resolved: boolean
  teacher_summary: string | null
  propagation_note: string | null
  debug: {
    error_type: string | null
    strategy: string | null
    attempts_on_strategy: number
    strategies_tried: string[]
    decision_reason: string | null
    leak_log: { turn: number; strategy: string; reason: string; action: 'regenerated' | 'templated' }[]
    models: Record<string, string | null>
    lines: { line_no: number; relation: string; verdict: 'ok' | 'broken'; path: 'sympy' | 'llm' }[]
  }
}

async function post(path: string, body: unknown): Promise<TutorView> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) return fail(res)
  return res.json()
}

export const analyze = (sessionId: string, language: string) =>
  post(`/api/sessions/${sessionId}/analyze`, { language })

export const turn = (
  sessionId: string,
  body: { message?: string; new_lines?: string[]; append_lines?: string[]; language: string },
) => post(`/api/sessions/${sessionId}/turn`, body)

/** A new photo of the same work, read into the same session. The student confirms it, then recheck(). */
export async function reupload(sessionId: string, attempt: File): Promise<TranscribeResult> {
  const form = new FormData()
  form.append('attempt', attempt)
  const res = await fetch(`/api/sessions/${sessionId}/reupload`, { method: 'POST', body: form })
  if (!res.ok) return fail(res)
  return res.json()
}

export const recheck = (sessionId: string) => post(`/api/sessions/${sessionId}/recheck`, {})
