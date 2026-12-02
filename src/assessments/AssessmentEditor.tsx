import { memo, useCallback, useEffect, useRef, useState } from 'react'
import type { PilotApi } from '../pilot/api/client'
import { ApiError, errorText } from '../pilot/api/errors'
import { ConfirmDialog } from '../pilot/components/ConfirmDialog'
import { MathText } from '../pilot/components/MathText'
import type { Assessment } from './types'
import './editor.css'

type DocumentKind = 'student' | 'key'
type Fields = { condition: string; answer: string }
type Draft = Fields & { variantId: string; taskId: string }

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
  id: string; number: number; text: string; disabled: boolean; edit: (id: string) => void
}) {
  return <li><div className="assessment-paper-line">
    <MathText text={text} />
    <button className="assessment-paper-edit" type="button" disabled={disabled}
      aria-label={`Редактировать задание ${number} с листа`} onClick={() => edit(id)}>✎</button>
  </div></li>
})

export function AssessmentEditor({ assessment, api, onChange, back }: {
  assessment: Assessment; api: PilotApi; onChange: (value: Assessment) => void; back: () => void
}) {
  const [variantId, setVariantId] = useState(assessment.variants[0]?.id)
  const [taskId, setTaskId] = useState<string>()
  const [documentKind, setDocumentKind] = useState<DocumentKind>('student')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [pending, setPending] = useState<'save' | 'move' | 'load' | DocumentKind | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [conflict, setConflict] = useState(false)
  const [leave, setLeave] = useState(false)
  const preview = useRef<HTMLElement>(null)
  const conditionField = useRef<HTMLTextAreaElement>(null)
  const answerField = useRef<HTMLTextAreaElement>(null)
  const intent = useRef<{ payload: string; key: string } | null>(null)

  const variant = assessment.variants.find(item => item.id === variantId) ?? assessment.variants[0]
  const selected = variant?.tasks.find(item => item.id === taskId) ?? variant?.tasks[0]
  const taskIndex = variant?.tasks.findIndex(item => item.id === selected?.id) ?? -1
  const live = draft?.variantId === variant?.id && draft?.taskId === selected?.id ? draft : selected
  const dirty = !!draft && !!selected && (draft.condition !== selected.condition || draft.answer !== selected.answer)
  const locked = !!pending || conflict
  const valid = !!live?.condition.trim() && !!live.answer.trim()

  const selectTask = useCallback((id: string) => {
    setTaskId(id); setDraft(null); setNotice(''); setError('')
  }, [])

  const editFromPaper = useCallback((id: string) => {
    if (id !== selected?.id) selectTask(id)
    const field = documentKind === 'key' ? answerField : conditionField
    field.current?.focus({ preventScroll: true })
    field.current?.scrollIntoView({ block: 'center', inline: 'nearest' })
  }, [documentKind, selected?.id, selectTask])

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  function write(field: keyof Fields, value: string) {
    if (!variant || !selected || !live) return
    setNotice('')
    setDraft({ variantId: variant.id, taskId: selected.id, condition: live.condition, answer: live.answer, [field]: value })
    setDocumentKind(field === 'answer' ? 'key' : 'student')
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

  async function move(offset: number) {
    if (!variant || taskIndex < 0 || !variant.tasks[taskIndex + offset] || dirty || locked) return
    const order = variant.tasks.map(item => item.position_id)
    const [position] = order.splice(taskIndex, 1)
    order.splice(taskIndex + offset, 0, position)
    setPending('move'); setError(''); setNotice('')
    try {
      const key = keyFor(['order', assessment.id, assessment.revision, order])
      onChange(await api.reorderAssessment(assessment.id, order, assessment.revision, key))
      setTaskId(selected?.id)
      intent.current = null
      setNotice('Порядок обновлен во всех вариантах')
    } catch (failure) { recordError(failure) }
    finally { setPending(null) }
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

  if (!variant || !selected || !live) return <section className="stack">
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
        <button className="primary" disabled={dirty || locked} onClick={() => void download('student')}>
          {pending === 'student' ? 'Готовим файл…' : 'Скачать задания PDF'}
        </button>
        <button disabled={dirty || locked} onClick={() => void download('key')}>
          {pending === 'key' ? 'Готовим файл…' : 'Скачать ответы PDF'}
        </button>
      </div>
    </div>

    {error && <div className="notice danger" role="alert">
      <p>{error}</p>
      {conflict && <button onClick={() => void reload()} disabled={!!pending}>Загрузить свежую версию</button>}
    </div>}

    <div className="assessment-editor-grid">
      <aside className="sheet assessment-inspector" aria-labelledby="assessment-task-editor">
        <div className="assessment-inspector-title">
          <h2 id="assessment-task-editor">Редактор заданий</h2>
          <button type="button" className="assessment-mobile-preview" onClick={() => {
            preview.current?.focus({ preventScroll: true })
            preview.current?.scrollIntoView({ block: 'start' })
          }}>К листу ↓</button>
        </div>
        <label className="assessment-variant-picker">Вариант
          <select value={variant.id} disabled={dirty || locked} onChange={event => {
            setVariantId(event.target.value); setTaskId(undefined); setDraft(null); setNotice(''); setError('')
          }}>
            {assessment.variants.map(item => <option value={item.id} key={item.id}>{item.number} из {assessment.variants.length}</option>)}
          </select>
        </label>
        <div className="assessment-task-select" role="group" aria-label="Задание для редактирования">
          {variant.tasks.map((item, index) => <button key={item.id} type="button" className="assessment-task-number"
            aria-label={`Задание ${index + 1}`} aria-pressed={item.id === selected.id}
            disabled={locked || (dirty && item.id !== selected.id)} onClick={() => {
              if (item.id !== selected.id) selectTask(item.id)
            }}>{index + 1}</button>)}
        </div>

        <form className="assessment-editor-form" onSubmit={event => { event.preventDefault(); void save() }}>
          <label>Условие задания {taskIndex + 1}
            <textarea ref={conditionField} required rows={4} maxLength={2000} value={live.condition} disabled={!!pending}
              onChange={event => write('condition', event.target.value)} />
          </label>
          <label>Ответ
            <textarea ref={answerField} required rows={2} maxLength={1000} value={live.answer} disabled={!!pending}
              onChange={event => write('answer', event.target.value)} />
          </label>
          <p className="assessment-editor-hint">Формулу можно записать между знаками $.</p>
          {dirty && <p className="assessment-draft-note">Проверьте ответ и сохраните правку перед скачиванием PDF.</p>}
          <div className="assessment-form-actions">
            <button type="submit" className="primary" disabled={!dirty || !valid || locked}>
              {pending === 'save' ? 'Сохраняем…' : 'Сохранить'}
            </button>
            {dirty && <button type="button" onClick={() => {
              setDraft(null); setNotice(''); if (!conflict) setError('')
            }} disabled={!!pending}>Отменить</button>}
          </div>
        </form>

        <div className="assessment-order" role="group" aria-label="Порядок заданий во всех вариантах">
          <span>Порядок во всех вариантах</span>
          <div className="assessment-order-buttons">
            <button type="button" disabled={taskIndex === 0 || dirty || locked} onClick={() => void move(-1)} aria-label="Переместить задание выше">↑</button>
            <button type="button" disabled={taskIndex === variant.tasks.length - 1 || dirty || locked} onClick={() => void move(1)} aria-label="Переместить задание ниже">↓</button>
          </div>
        </div>
        {notice && <p className="assessment-editor-status" role="status">{notice}</p>}
      </aside>

      <section className="assessment-preview" ref={preview} tabIndex={-1} aria-labelledby="assessment-preview-label">
        <div className="assessment-preview-toolbar">
          <h2 id="assessment-preview-label">Предпросмотр</h2>
          <div className="assessment-preview-switch" role="group" aria-label="Документ для предпросмотра">
            <button type="button" aria-pressed={documentKind === 'student'} onClick={() => setDocumentKind('student')}>Задания</button>
            <button type="button" aria-pressed={documentKind === 'key'} onClick={() => setDocumentKind('key')}>Ответы</button>
          </div>
        </div>
        <article className="assessment-paper" aria-label={`А4, вариант ${variant.number}`}>
          <div className="assessment-paper-heading">
            <h3>{documentKind === 'key' ? `Ответы · ${assessment.plan.title}` : assessment.plan.title}</h3>
            {documentKind === 'student' && <p>{assessment.plan.request.grade} класс · {assessment.plan.request.duration_minutes} мин</p>}
          </div>
          <strong className="assessment-paper-variant">Вариант {variant.number}</strong>
          <ol className="assessment-paper-tasks">
            {variant.tasks.map((item, index) => {
              const adjusted = item.id === selected.id ? live : item
              return <PaperTask key={item.id} id={item.id} number={index + 1} edit={editFromPaper}
                disabled={locked || (dirty && item.id !== selected.id)}
                text={documentKind === 'student' ? adjusted.condition : adjusted.answer} />
            })}
          </ol>
        </article>
      </section>
    </div>

    {leave && <ConfirmDialog close={() => setLeave(false)} value={{
      title: 'Выйти из редактора?', body: <p>Текущая правка не сохранена.</p>, label: 'Выйти без сохранения', confirm: back,
    }} />}
  </section>
}
