import { useLayoutEffect, useRef, useState } from 'react'
import { MathfieldElement } from 'mathlive'
import 'mathlive/fonts.css'
import { completeMath, paperParts, paperValue, type PaperPart } from './paperText'

MathfieldElement.fontsDirectory = null
MathfieldElement.soundsDirectory = null
MathfieldElement.locale = 'ru'

const mathTools = [
  { name: 'Формула', symbol: '+', latex: '' },
  { name: 'Дробь', symbol: '½', latex: '\\frac{#?}{#?}' },
  { name: 'Степень', symbol: 'x²', latex: '{#?}^{#?}' },
  { name: 'Корень', symbol: '√', latex: '\\sqrt{#?}' },
]

function readText(node: HTMLElement) {
  return node.innerText.replaceAll('\u00a0', ' ')
}

function TextEditor({ part, disabled, register, focus, change }: {
  part: PaperPart & { kind: 'text' }; disabled: boolean
  register: (id: number, element: HTMLElement | null) => void
  focus: (id: number) => void; change: (id: number, value: string) => void
}) {
  const node = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    if (node.current && readText(node.current) !== part.value) node.current.textContent = part.value
  }, [part.value])
  return <span ref={element => { node.current = element; register(part.id, element) }}
    className="paper-text-input" contentEditable={disabled ? false : 'plaintext-only'}
    role="textbox" aria-label="Текст задания" aria-multiline="true"
    onFocus={() => focus(part.id)} onInput={event => change(part.id, readText(event.currentTarget))} />
}

function MathEditor({ part, disabled, register, focus, change }: {
  part: PaperPart & { kind: 'math' }; disabled: boolean
  register: (id: number, element: HTMLElement | null) => void
  focus: (id: number) => void; change: (id: number, value: string) => void
}) {
  const host = useRef<HTMLSpanElement>(null)
  const field = useRef<MathfieldElement>(null)
  const handlers = useRef({ register, focus, change, content: part.value })
  handlers.current = { register, focus, change, content: part.value }

  useLayoutEffect(() => {
    const el = new MathfieldElement()
    el.mathVirtualKeyboardPolicy = 'manual'
    el.setAttribute('aria-label', 'Математическая формула')
    host.current?.append(el)
    el.setValue(handlers.current.content, { silenceNotifications: true })
    const onInput = () => handlers.current.change(part.id, el.value)
    const onFocus = () => handlers.current.focus(part.id)
    el.addEventListener('input', onInput)
    el.addEventListener('focus', onFocus)
    field.current = el
    handlers.current.register(part.id, el)
    return () => {
      el.removeEventListener('input', onInput)
      el.removeEventListener('focus', onFocus)
      handlers.current.register(part.id, null)
      el.remove()
    }
  }, [part.id])

  useLayoutEffect(() => {
    if (field.current) field.current.disabled = disabled
  }, [disabled])

  return <span className={part.open.length > 1 && part.open !== '\\(' ? 'paper-math-block' : 'paper-math-inline'} ref={host} />
}

export default function PaperEditField({ text, startPart, disabled, label, onChange }: {
  text: string; startPart?: number; disabled: boolean; label: string
  onChange: (value: string, complete: boolean) => void
}) {
  const [parts, setParts] = useState(() => paperParts(text))
  const lastParts = useRef(parts)
  const nextId = useRef(parts.length)
  const [active, setActive] = useState(startPart ?? parts.find(part => part.value.trim())?.id ?? 0)
  const activePart = parts.find(part => part.id === active)
  const requestedFocus = useRef<{ id: number; structure?: string } | null>({ id: active })
  const nodes = useRef(new Map<number, HTMLElement>())
  const textCursor = useRef<{ id: number; offset: number } | null>(null)

  function register(id: number, node: HTMLElement | null) {
    if (node) nodes.current.set(id, node)
    else nodes.current.delete(id)
  }

  useLayoutEffect(() => {
    const request = requestedFocus.current
    if (!request || disabled) return
    const openingMath = nodes.current.get(request.id) instanceof MathfieldElement
    // Let MathLive finish its keyboard focus handoff before focusing a newly mounted field.
    const frame = window.setTimeout(() => {
      const node = nodes.current.get(request.id)
      if (!node?.isConnected || requestedFocus.current !== request) return
      requestedFocus.current = null
      if (node instanceof MathfieldElement) {
        node.focus()
        if (request.structure) node.insert(request.structure, { selectionMode: 'placeholder' })
      } else {
        node.focus({ preventScroll: true })
        const range = document.createRange()
        range.selectNodeContents(node)
        range.collapse(false)
        const selection = window.getSelection()
        selection?.removeAllRanges()
        selection?.addRange(range)
      }
    }, openingMath ? 100 : 0)
    return () => clearTimeout(frame)
  }, [parts, disabled])

  function commit(next: PaperPart[]) {
    lastParts.current = next
    setParts(next)
    onChange(paperValue(next), next.every(part => part.kind === 'text' || completeMath(part.value)))
  }

  function change(id: number, value: string) {
    commit(lastParts.current.map(part => part.id === id ? { ...part, value } : part))
  }

  function rememberCursor() {
    const node = nodes.current.get(active)
    const selection = window.getSelection()
    if (activePart?.kind !== 'text' || !node || !selection?.rangeCount || !node.contains(selection.anchorNode)) return
    const before = document.createRange()
    before.selectNodeContents(node)
    before.setEnd(selection.anchorNode!, selection.anchorOffset)
    textCursor.current = { id: active, offset: before.toString().length }
  }

  function insertFormula(structure: string) {
    const node = nodes.current.get(active)
    if (node instanceof MathfieldElement) {
      node.focus()
      if (structure) node.insert(structure, { selectionMode: 'placeholder' })
      return
    }
    rememberCursor()
    const text = activePart?.kind === 'text' ? activePart : parts.at(-1)!
    const point = textCursor.current?.id === text.id ? textCursor.current.offset : text.value.length
    const formula = { id: nextId.current++, kind: 'math', value: '', open: '$', close: '$' } as const
    const tail = { id: nextId.current++, kind: 'text', value: text.value.slice(point) } as const
    requestedFocus.current = { id: formula.id, structure }
    commit(parts.flatMap(part => part.id === text.id
      ? [{ ...text, value: text.value.slice(0, point) }, formula, tail] : [part]))
  }

  function removeFormula() {
    const index = parts.findIndex(part => part.id === active)
    const before = parts[index - 1]
    const after = parts[index + 1]
    if (before?.kind !== 'text' || after?.kind !== 'text') return
    requestedFocus.current = { id: before.id }
    commit([...parts.slice(0, index - 1), { ...before, value: before.value + after.value }, ...parts.slice(index + 2)])
  }

  return <div className="paper-edit-field" role="group" aria-label={label}>
    <div className="paper-edit-content" onBlur={rememberCursor} onKeyUp={rememberCursor} onPointerUp={rememberCursor}>
      {parts.map(part => part.kind === 'text'
        ? <TextEditor key={part.id} part={part} disabled={disabled} register={register} focus={setActive} change={change} />
        : <MathEditor key={part.id} part={part} disabled={disabled} register={register} focus={setActive} change={change} />)}
    </div>
    <div className="paper-math-tools" role="group" aria-label="Вставить математический знак">
      {mathTools.map(tool => <button key={tool.name} type="button" disabled={disabled}
        onPointerDown={event => { rememberCursor(); event.preventDefault() }} onClick={() => insertFormula(tool.latex)}>
        <span aria-hidden="true">{tool.symbol}</span> {tool.name}
      </button>)}
      {activePart?.kind === 'math' && <button type="button" disabled={disabled}
        onClick={removeFormula}>Убрать формулу</button>}
    </div>
  </div>
}
