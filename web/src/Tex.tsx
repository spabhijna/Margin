import katex from 'katex'
import { useMemo } from 'react'

/** Renders LaTeX with KaTeX. Bad LaTeX shows as red source text instead of throwing. */
export default function Tex({ latex }: { latex: string }) {
  const html = useMemo(
    () => katex.renderToString(latex, { throwOnError: false, displayMode: false }),
    [latex],
  )
  return <span dangerouslySetInnerHTML={{ __html: html }} />
}
