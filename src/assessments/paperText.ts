export type PaperPart = { id: number; value: string } & (
  { kind: 'text' } | { kind: 'math'; open: string; close: string }
)

const delimiters = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$([^$\n]+?)\$/g

export function paperParts(value: string): PaperPart[] {
  const parts: PaperPart[] = []
  let end = 0
  for (const match of value.matchAll(delimiters)) {
    parts.push({ id: parts.length, kind: 'text', value: value.slice(end, match.index) })
    const [open, close] = match[1] !== undefined ? ['$$', '$$']
      : match[2] !== undefined ? ['\\[', '\\]'] : match[3] !== undefined ? ['\\(', '\\)'] : ['$', '$']
    parts.push({ id: parts.length, kind: 'math', value: match[1] ?? match[2] ?? match[3] ?? match[4], open, close })
    end = match.index + match[0].length
  }
  parts.push({ id: parts.length, kind: 'text', value: value.slice(end) })
  return parts
}

export function paperValue(parts: PaperPart[]) {
  return parts.map(part => part.kind === 'text' ? part.value : `${part.open}${part.value}${part.close}`).join('')
}

export function completeMath(value: string) {
  return !!value.trim() && !/\\placeholder\b|\{\s*\}/.test(value)
}
