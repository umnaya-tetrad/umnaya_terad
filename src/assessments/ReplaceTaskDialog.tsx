import { useEffect, useRef, useState } from 'react'

export type Replacement = { instruction: string; scope: 'variant' | 'all' }

export function ReplaceTaskDialog({ number, variantCount, busy, error, retry, close, submit }: {
  number: number
  variantCount: number
  busy: boolean
  error: string
  retry: boolean
  close: () => void
  submit: (value: Replacement) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [instruction, setInstruction] = useState('')
  const [scope, setScope] = useState<Replacement['scope']>('variant')

  useEffect(() => {
    const element = dialog.current!
    const trigger = document.activeElement
    element.showModal()
    return () => {
      element.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus()
    }
  }, [])

  return <dialog className="assessment-replace-dialog" ref={dialog} aria-labelledby="assessment-replace-title"
    onCancel={event => { event.preventDefault(); if (!busy) close() }}>
    <form className="stack" onSubmit={event => {
      event.preventDefault()
      if (!busy && instruction.trim()) submit({ instruction: instruction.trim(), scope })
    }}>
      <h2 id="assessment-replace-title">Заменить задание {number}</h2>
      <label>Что изменить?
        <textarea required maxLength={1000} rows={3} value={instruction} disabled={busy}
          placeholder="Например, добавьте дроби в уравнение"
          onChange={event => setInstruction(event.target.value)} />
      </label>
      {variantCount > 1 && <fieldset className="assessment-replace-scope" disabled={busy}>
        <legend>Где заменить?</legend>
        <label><input type="radio" name="assessment-replacement-scope" checked={scope === 'variant'}
          onChange={() => setScope('variant')} /> Только в этом варианте</label>
        <label><input type="radio" name="assessment-replacement-scope" checked={scope === 'all'}
          onChange={() => setScope('all')} /> Во всех вариантах</label>
      </fieldset>}
      {error && <p className="notice danger" role="alert">{error}</p>}
      {busy && <p className="help" role="status">Готовим новое условие и ответ…</p>}
      <div className="dialog-buttons">
        <button type="button" disabled={busy} onClick={close}>Отменить</button>
        <button className="primary" type="submit" disabled={busy || !instruction.trim()}>
          {retry ? 'Запустить заново' : 'Заменить'}
        </button>
      </div>
    </form>
  </dialog>
}
