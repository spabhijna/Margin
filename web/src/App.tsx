import { useState } from 'react'
import Confirm from './Confirm'
import Tutor from './Tutor'
import Upload from './Upload'
import type { Language, Line, TranscribeResult } from './types'

export default function App() {
  const [result, setResult] = useState<TranscribeResult | null>(null)
  const [lines, setLines] = useState<Line[] | null>(null) // set once the student confirms
  const [language, setLanguage] = useState<Language>('English')

  if (result && lines) return <Tutor sessionId={result.session_id} lines={lines} language={language} onLanguage={setLanguage} />
  if (result) return <Confirm result={result} language={language} onLanguage={setLanguage} onConfirmed={setLines} />
  return <Upload onDone={setResult} />
}
