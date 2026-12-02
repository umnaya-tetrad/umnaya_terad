import { lazy, memo, Suspense, useEffect, useId, useRef, useState } from 'react'
import type { PilotApi } from '../pilot/api/client'
import { ApiError, errorText } from '../pilot/api/errors'
import { ConfirmDialog } from '../pilot/components/ConfirmDialog'
import { MathText } from '../pilot/components/MathText'
import { paperParts } from './paperText'
import { usePaperDrag } from './usePaperDrag'
import type { Assessment } from './types'
import './editor.css'

type DocumentKind = 'student' | 'key'
type Fields = { condition: string; answer: string }
type Draft = Fields & { variantId: string; taskId: string; complete: Record<keyof Fields, boolean>; startPart?: number }
const PaperEditField = lazy(() => import('./PaperEditField'))

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000)
}

const PaperTask = memo(function PaperTask({ id, number, text, disabled, edit }: {
  id: string; number: number; text: string; disabled: boolean; edit: (id: string, startPart?: number) => void
}) {
  const description = useId()
  return <button className="assessment-paper-read" type="button" disabled={disabled}
      aria-label={`Редактировать задание ${number} с листа`} aria-describedby={description} onClick={event => {
        const segment = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-paper-part]') : null
        edit(id, segment ? Number(segment.dataset.paperPart) : undefined)
      }}>
      <span className="assessment-paper-text" id={description}>{paperParts(text).map(part => part.kind === 'text'
        ? <span key={part.id} data-paper-part={part.id}>{part.value}</span>
        : <span key={part.id} data-paper-part={part.id} data-math-part><MathText text={`${part.open}${part.value}${part.close}`} /></span>)}</span>
      <span className="assessment-paper-pencil" aria-hidden="true">✎</span>
  </button>
})

export function AssessmentEditor({ assessment, api, onChange, back }: {
  assessment: Assessment; api: PilotApi; onChange: (value: Assessment) => void; back: () => void
}) {
  const [variantId, setVariantId] = useState(assessment.variants[0]?.id)
  const [taskId, setTaskId] = useState<string>()
  const [documentKind, setDocumentKind] = useState<DocumentKind>('student')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [pending, setPending] = useState<'save' | 'move' | 'load' | DocumentKind | null>(null)
  const [pendingOrder, setPendingOrder] = useState<string[] | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [conflict, setConflict] = useState(false)
  const [leave, setLeave] = useState(false)
  const intent = useRef<{ payload: string; key: string } | null>(null)

  const variant = assessment.variants.find(item => item.id === variantId) ?? assessment.variants[0]
  const tasks = variant?.tasks ?? []
  const tasksByPosition = new Map(tasks.map(task => [task.position_id, task]))
  const shownTasks = pendingOrder ? pendingOrder.flatMap(position => tasksByPosition.get(position) ?? []) : tasks
  const selected = shownTasks.find(item => item.id === taskId) ?? shownTasks[0]
  const taskIndex = shownTasks.findIndex(item => item.id === selected?.id)
  const field = documentKind === 'key' ? 'answer' : 'condition'
  const dirty = !!draft && !!selected && (draft.condition !== selected.condition || draft.answer !== selected.answer ||
    !draft.complete.condition || !draft.complete.answer)
  const locked = !!pending || conflict
  const drag = usePaperDrag((from, to) => void move(from, to))
  const switchingLocked = !!drag.target || (!!pending && pending !== 'move')
  const reorderDisabled = locked || !!draft || shownTasks.length < 2
  const orderControlsDisabled = reorderDisabled || !!drag.target
  const valid = !!draft && !!draft.condition.trim() && draft.condition.length <= 2000 && !!draft.answer.trim() &&
    draft.answer.length <= 1000 && draft.complete.condition && draft.complete.answer

  function editFromPaper(id: string, startPart?: number) {
    const task = variant?.tasks.find(item => item.id === id)
    if (!variant || !task || locked || dirty) return
    setTaskId(id); setNotice(''); setError('')
    setDraft({ variantId: variant.id, taskId: id, condition: task.condition, answer: task.answer,
      complete: { condition: true, answer: true }, startPart })
  }

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  function write(value: string, complete: boolean) {
    setNotice('')
    setDraft(current => current ? { ...current, [field]: value, complete: { ...current.complete, [field]: complete } } : null)
  }

  function switchDocument(next: DocumentKind) {
    if (next === documentKind) return
    setDraft(current => current ? { ...current, startPart: undefined } : null)
    setDocumentKind(next)
  }

  function keyFor(operation: unknown) {
    const payload = JSON.stringify(operation)
    if (!intent.current || intent.current.payload !== payload) intent.current = { payload, key: crypto.randomUUID() }
    return intent.current.key
  }

  function recordError(failure: unknown) {
    if (failure instanceof ApiError && failure.status === 409) {
      setConflict(true)
      setError('Работа обновилась в другом окне. Загрузите свежую версию.')
      return
    }
    setError(errorText(failure))
  }

  async function save() {
    if (!dirty || !draft || !valid || locked) return
    const body = { condition: draft.condition.trim(), answer: draft.answer.trim() }
    setPending('save'); setError(''); setNotice('')
    try {
      const key = keyFor(['edit', assessment.id, draft.variantId, draft.taskId, assessment.revision, body])
      onChange(await api.editAssessmentTask(assessment.id, draft.variantId, draft.taskId, body, assessment.revision, key))
      intent.current = null
      setDraft(null)
      setNotice('Изменения сохранены')
    } catch (failure) { recordError(failure) }
    finally { setPending(null) }
  }

  async function move(from: number, to: number) {
    if (reorderDisabled || from === to || !tasks[from] || !tasks[to]) return
    const order = tasks.map(item => item.position_id)
    const [position] = order.splice(from, 1)
    order.splice(to, 0, position)
    setTaskId(tasks[from].id)
    setPendingOrder(order); setPending('move'); setError(''); setNotice('')
    try {
      const key = keyFor(['order', assessment.id, assessment.revision, order])
      onChange(await api.reorderAssessment(assessment.id, order, assessment.revision, key))
      intent.current = null
      setNotice('Порядок сохранён во всех вариантах')
    } catch (failure) { recordError(failure) }
    finally { setPendingOrder(null); setPending(null) }
  }

  async function reload() {
    setPending('load'); setError(''); setNotice('')
    try {
      const latest = await api.getAssessment(assessment.id)
      const savedTask = latest.variants.find(item => item.id === draft?.variantId)?.tasks.some(item => item.id === draft?.taskId)
      onChange(latest)
      setConflict(false)
      intent.current = null
      if (!savedTask) setDraft(null)
      setNotice(draft && savedTask ? 'Версия обновлена. Проверьте свою правку перед сохранением.' : 'Версия обновлена')
    } catch (failure) { recordError(failure) }
    finally { setPending(null) }
  }

  async function download(kind: DocumentKind) {
    if (dirty || locked) return
    setPending(kind); setError(''); setNotice('')
    try {
      const blob = await api.getAssessmentPdf(assessment.id, kind, assessment.revision)
      const title = assessment.plan.title.replace(/[<>:"/\\|?*\u0000-\u001F]/g, ' ').trim().slice(0, 100)
      saveFile(blob, `${title || 'Контрольная работа'} - ${kind === 'student' ? 'задания' : 'ответы'}.pdf`)
    } catch (failure) { recordError(failure) }
    finally { setPending(null) }
  }

  if (!variant || !selected) return <section className="stack">
    <button className="back" onClick={back}>К работам</button>
    <p className="sheet">В этой работе пока нет заданий.</p>
  </section>

  return <section className="assessment-editor stack">
    <button className="back" disabled={!!pending} onClick={() => dirty ? setLeave(true) : back()}>К работам</button>
    <div className="sheet assessment-editor-header">
      <div className="assessment-editor-heading">
        <p className="assessment-editor-context">{assessment.plan.request.grade} класс · {assessment.plan.request.duration_minutes} мин</p>
        <h1>{assessment.plan.title}</h1>
      </div>
      <div className="assessment-downloads" role="group" aria-label="Скачать документы">
        <button className="primary" disabled={dirty || locked || !!drag.target} onClick={() => void download('student')}>
          {pending === 'student' ? 'Готовим файл…' : 'Скачать задания PDF'}
        </button>
        <button disabled={dirty || locked || !!drag.target} onClick={() => void download('key')}>
          {pending === 'key' ? 'Готовим файл…' : 'Скачать ответы PDF'}
        </button>
      </div>
    </div>

    {error && <div className="notice danger" role="alert">
      <p>{error}</p>
      {conflict && <button onClick={() => void reload()} disabled={!!pending}>Загрузить свежую версию</button>}
    </div>}

    <section className="assessment-preview stack" aria-labelledby="assessment-preview-label">
      <div className="sheet assessment-preview-toolbar">
        <label className="assessment-variant-picker">Вариант
          <select value={variant.id} disabled={!!draft || switchingLocked} onChange={event => {
            setVariantId(event.target.value); setTaskId(undefined); setDraft(null); setNotice(''); setError('')
          }}>
            {assessment.variants.map(item => <option value={item.id} key={item.id}>{item.number} из {assessment.variants.length}</option>)}
          </select>
        </label>
        <div className="assessment-preview-switch" role="group" aria-label="Документ для предпросмотра">
          <button type="button" aria-pressed={documentKind === 'student'} onClick={() => switchDocument('student')}
            disabled={switchingLocked || draft?.complete[field] === false}>Задания</button>
          <button type="button" aria-pressed={documentKind === 'key'} onClick={() => switchDocument('key')}
            disabled={switchingLocked || draft?.complete[field] === false}>Ответы</button>
        </div>
      </div>
      <details className="sheet assessment-order">
        <summary>Порядок заданий во всех вариантах</summary>
        <div className="assessment-order-controls">
          <label>Задание
            <select value={selected.id} disabled={orderControlsDisabled} onChange={event => setTaskId(event.target.value)}>
              {shownTasks.map((task, index) => <option key={task.id} value={task.id}>{index + 1}</option>)}
            </select>
          </label>
          <div className="assessment-order-buttons">
            <button type="button" disabled={taskIndex === 0 || orderControlsDisabled} onClick={() => void move(taskIndex, taskIndex - 1)} aria-label="Переместить задание выше">↑</button>
            <button type="button" disabled={taskIndex === shownTasks.length - 1 || orderControlsDisabled} onClick={() => void move(taskIndex, taskIndex + 1)} aria-label="Переместить задание ниже">↓</button>
          </div>
        </div>
      </details>
      <div className="assessment-preview-intro">
        <h2 id="assessment-preview-label">Предпросмотр</h2>
        {!draft && <p className="help">Нажмите на текст, чтобы править. Потяните за ручку, чтобы поменять порядок.</p>}
        {pendingOrder ? <p className="context" role="status">Сохраняем порядок во всех вариантах…</p>
          : notice && <p className="assessment-editor-status" role="status">{notice}</p>}
      </div>
      <article className="assessment-paper" aria-label={`А4, вариант ${variant.number}`}>
        <div className="assessment-paper-heading">
          <h3>{documentKind === 'key' ? `Ответы · ${assessment.plan.title}` : assessment.plan.title}</h3>
          {documentKind === 'student' && <p>{assessment.plan.request.grade} класс · {assessment.plan.request.duration_minutes} мин</p>}
        </div>
        <strong className="assessment-paper-variant">Вариант {variant.number}</strong>
        <ol className="assessment-paper-tasks" ref={drag.list} onPointerMove={drag.move} onPointerUp={drag.finish}
          onPointerCancel={drag.interrupted} onLostPointerCapture={drag.interrupted}
          onKeyDown={event => { if (event.key === 'Escape') drag.cancel() }}>
          {shownTasks.map((item, index) => draft?.taskId === item.id
            ? <li className="assessment-paper-active" key={item.id}>
              <Suspense fallback={<p role="status">Открываем редактор…</p>}>
                <PaperEditField key={field} text={draft[field]} startPart={draft.startPart}
                  disabled={!!pending} label={field === 'condition' ? `Условие задания ${index + 1}` : `Ответ к заданию ${index + 1}`}
                  onChange={write} />
              </Suspense>
              {!draft.complete[field] && <p className="help">Заполните формулу или уберите её.</p>}
              {draft.condition.length > 2000 || draft.answer.length > 1000 ? <p className="help">Сократите текст задания или ответа перед сохранением.</p> : null}
              <div className="assessment-paper-actions">
                <button type="button" className="primary" disabled={!dirty || !valid || locked} onClick={() => void save()}>
                  {pending === 'save' ? 'Сохраняем…' : 'Сохранить'}
                </button>
                <button type="button" disabled={!!pending} onClick={() => { setDraft(null); setNotice(''); if (!conflict) setError('') }}>Отменить</button>
              </div>
            </li>
            : <li key={item.id} data-position={item.position_id}
              data-dragging={drag.target?.from === index || undefined}
              data-drop={drag.target?.to === index && drag.target.from !== index
                ? (drag.target.from > index ? 'before' : 'after') : undefined}>
              <div className="assessment-paper-row">
                <PaperTask id={item.id} number={index + 1} edit={editFromPaper} disabled={locked || !!draft || !!drag.target} text={item[field]} />
                {shownTasks.length > 1 && <button className="assessment-paper-grip" type="button" disabled={reorderDisabled}
                  aria-label={`Перетащить задание ${index + 1}`} aria-keyshortcuts="ArrowUp ArrowDown"
                  onContextMenu={event => event.preventDefault()}
                  onPointerDown={event => drag.start(event, index)} onKeyDown={event => {
                    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
                    event.preventDefault()
                    if (!drag.target) void move(index, index + (event.key === 'ArrowUp' ? -1 : 1))
                  }}>
                  <span className="assessment-grip-dots" aria-hidden="true" />
                </button>}
              </div>
            </li>)}
        </ol>
      </article>
    </section>

    {leave && <ConfirmDialog close={() => setLeave(false)} value={{
      title: 'Выйти из редактора?', body: <p>Текущая правка не сохранена.</p>, label: 'Выйти без сохранения', confirm: back,
    }} />}
  </section>
}
