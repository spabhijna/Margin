import Tex from './Tex'

/** Text with $...$ maths segments rendered by KaTeX. */
export default function RichText({ text }: { text: string }) {
  const parts = text.split(/(\$[^$]+\$)/g)
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith('$') && p.endsWith('$') && p.length > 2 ? <Tex key={i} latex={p.slice(1, -1)} /> : <span key={i}>{p}</span>,
      )}
    </>
  )
}
