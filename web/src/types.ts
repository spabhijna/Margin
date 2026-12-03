export interface Line {
  line_no: number
  latex: string
  sympy_expr: string | null
  bbox: [number, number, number, number] | null // x, y, w, h, each 0..1 of the image; null for typed lines
  confidence: number
}

export interface Transcription {
  question_text: string
  question_latex: string | null
  lines: Line[]
  reader_model: string | null // 'provider:model' that actually read the photo
}

export interface TranscribeResult {
  session_id: string
  transcription: Transcription
}

// Lines below this confidence get a warning style so the student double-checks them.
export const LOW_CONFIDENCE = 0.7

export const LANGUAGES = ['English', 'Hindi', 'Kannada', 'Hinglish'] as const
export type Language = (typeof LANGUAGES)[number]
