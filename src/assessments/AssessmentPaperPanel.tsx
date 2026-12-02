import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { PilotApi } from '../pilot/api/client'
import { ConfirmDialog } from '../pilot/components/ConfirmDialog'
import { MathText } from '../pilot/components/MathText'
import { assessmentError } from './errors'
import type { Assessment, PaperScan, PrintRun, PrintRunSummary } from './types'
import './paper-panel.css'

const scanLabels = {
  queued: 'В очереди', processing: 'Читаем код', matched: 'Сопоставлен', needs_review: 'Уточните данные',
}
const copyLabels = { assembled: 'Собрана', incomplete: 'Ждём листы или код', conflict: 'Проверьте коды и порядок листов' }
const reviewLabels = {
  waiting: 'Готово к разбору', queued: 'В очереди', processing: 'В разборе', ready: 'Разобрана', failed: 'Сбой разбора',
}

function ScanEditor({ scan, source, save, cancel, busy }: {
  scan: PaperScan; source: string; busy: boolean; cancel: () => void
  save: (value: { page_code?: string; student_code: string; task_number?: number; continuation_number?: number }) => void
}) {
  const [pageCode, setPageCode] = useState(scan.short_code ?? '')
  const [studentCode, setStudentCode] = useState(scan.student_code ?? '')
  const [task, setTask] = useState(scan.task_number?.toString() ?? '')
  const [part, setPart] = useState(scan.continuation_number?.toString() ?? '')
  return <form className="assessment-scan-editor stack" onSubmit={event => {
    event.preventDefault()
    save({ page_code: pageCode || undefined, student_code: studentCode, task_number: task ? Number(task) : undefined,
      continuation_number: part ? Number(part) : undefined })
  }}>
    <a href={source} target="_blank" rel="noreferrer"><img src={source} alt="Загруженный лист" /></a>
    <label>Код листа
      <input value={pageCode} onChange={event => setPageCode(event.target.value)} required maxLength={10}
        pattern="[0-9a-fA-F]{10}" disabled={busy} />
    </label>
    <label>Код ученика
      <input value={studentCode} onChange={event => setStudentCode(event.target.value)} required maxLength={4}
        pattern="[0-9]{4}" inputMode="numeric" disabled={busy} />
    </label>
    {(!scan.page_id || scan.copy_number === null) && <label>Номер задания на дополнительном листе
      <input type="number" min={1} max={20} value={task} onChange={event => setTask(event.target.value)} disabled={busy} />
    </label>}
    {(!scan.page_id || scan.copy_number === null) && <label>Номер части продолжения
      <input type="number" min={1} max={20} value={part} onChange={event => setPart(event.target.value)} disabled={busy} />
    </label>}
    <div className="button-row">
      <button className="primary" type="submit" disabled={busy}>Сохранить</button>
      <button type="button" onClick={cancel} disabled={busy}>Отмена</button>
    </div>
  </form>
}

export function AssessmentPaperPanel({ assessment, api, locked, saveFile }: {
  assessment: Assessment; api: PilotApi; locked: boolean; saveFile: (blob: Blob, name: string) => void
}) {
  const [runs, setRuns] = useState<PrintRunSummary[]>([])
  const [selected, setSelected] = useState('')
  const [run, setRun] = useState<PrintRun | null>(null)
  const [copies, setCopies] = useState('30')
  const [spares, setSpares] = useState('5')
  const [moreSpares, setMoreSpares] = useState('5')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [editing, setEditing] = useState<string>()
  const [removing, setRemoving] = useState<PaperScan>()
  const intent = useRef<{ fingerprint: string; id: string } | null>(null)
  const spareIntent = useRef<{ fingerprint: string; id: string } | null>(null)
  const id = assessment.id

  useEffect(() => {
    const request = new AbortController()
    void api.listAssessmentPrintRuns(id, request.signal).then(result => {
      if (request.signal.aborted) return
      setRuns(result)
      setSelected(result[0]?.id ?? '')
    }, failure => { if (!request.signal.aborted) setError(assessmentError(failure)) })
    return () => request.abort()
  }, [api, id])

  const inFlight = run?.scans.some(scan => scan.status === 'processing' || scan.status === 'queued') ||
    run?.copies.some(copy => copy.reviews.some(review => review.status === 'queued' || review.status === 'processing'))
  useEffect(() => {
    if (!selected) return
    const request = new AbortController()
    const refresh = () => void api.getAssessmentPrintRun(id, selected, request.signal).then(result => {
      if (!request.signal.aborted) setRun(result)
    }, failure => { if (!request.signal.aborted) setError(assessmentError(failure)) })
    refresh()
    const interval = inFlight ? window.setInterval(refresh, 3500) : undefined
    return () => { request.abort(); window.clearInterval(interval) }
  }, [api, id, selected, inFlight])

  async function perform(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() }
    catch (failure) { setError(assessmentError(failure)) }
    finally { setBusy(false) }
  }

  function create(event: FormEvent) {
    event.preventDefault()
    const body = { copies: Number(copies), spares: Number(spares) }
    const fingerprint = JSON.stringify([assessment.revision, body])
    if (intent.current?.fingerprint !== fingerprint) intent.current = { fingerprint, id: crypto.randomUUID() }
    const key = intent.current.id
    void perform(async () => {
      const { id: runId } = await api.createAssessmentPrintRun(id, body, assessment.revision, key)
      setRuns(await api.listAssessmentPrintRuns(id))
      setSelected(runId)
      setRun(await api.getAssessmentPrintRun(id, runId))
      intent.current = null
      setNotice('Бланки готовы к печати')
    })
  }

  function upload(files: File[]) {
    if (!run || !files.length) return
    void perform(async () => {
      const result = await api.uploadAssessmentPapers(id, run.id, files)
      setNotice(`Принято листов: ${result.matched_qr}. Уточнить: ${result.needs_review}. Повторы: ${result.duplicates}.`)
      setRun(await api.getAssessmentPrintRun(id, run.id))
    })
  }

  function pdf(part: 'main' | 'spares') {
    if (!run) return
    void perform(async () => saveFile(
      await api.assessmentPaperPdf(id, run.id, part),
      part === 'main' ? 'Бланки контрольной.pdf' : 'Дополнительные листы.pdf',
    ))
  }

  return <section className="sheet stack assessment-paper-panel" aria-label="Бланки контрольной">
    <form className="stack" onSubmit={create}>
      <h2>Печать бланков</h2>
      <div className="assessment-print-numbers">
        <label>Ученики
          <input required type="number" min={1} max={40} inputMode="numeric" value={copies}
            onChange={event => setCopies(event.target.value)} disabled={busy || locked} />
        </label>
        <label>Запасные листы
          <input required type="number" min={0} max={80} inputMode="numeric" value={spares}
            onChange={event => setSpares(event.target.value)} disabled={busy || locked} />
        </label>
      </div>
      <button className="primary assessment-fit" type="submit" disabled={busy || locked}>Подготовить тираж</button>
    </form>
    {runs.length > 0 && <label>Тираж
      <select value={selected} disabled={busy} onChange={event => { setSelected(event.target.value); setRun(null); setEditing(undefined) }}>
        {runs.map(item => <option key={item.id} value={item.id}>
          {new Date(item.created_at).toLocaleString('ru-RU')} · {item.copies} экз.
        </option>)}
      </select>
    </label>}
    {selected && run?.id === selected && <>
      <div className="button-row">
        <button type="button" onClick={() => pdf('main')} disabled={busy}>Скачать бланки PDF</button>
        {run.has_spares && <button type="button" onClick={() => pdf('spares')} disabled={busy}>Скачать запасные листы</button>}
      </div>
      <details>
        <summary>Добавить запасные листы</summary>
        <form className="stack" onSubmit={event => {
          event.preventDefault()
          const count = Number(moreSpares)
          const fingerprint = JSON.stringify([run.id, count])
          if (spareIntent.current?.fingerprint !== fingerprint) spareIntent.current = { fingerprint, id: crypto.randomUUID() }
          const key = spareIntent.current.id
          void perform(async () => {
            saveFile(await api.addAssessmentSpares(id, run.id, count, key), 'Новые запасные листы.pdf')
            spareIntent.current = null
          })
        }}>
          <label>Сколько листов добавить
            <input required type="number" min={1} max={40} value={moreSpares}
              onChange={event => setMoreSpares(event.target.value)} disabled={busy} />
          </label>
          <button type="submit" className="assessment-fit" disabled={busy}>Скачать новые листы</button>
        </form>
      </details>
      <details>
        <summary>Коды учеников · {run.student_codes.length}</summary>
        <p>Раздайте каждому по одному коду. Ученик вписывает его на каждом листе.</p>
        <ul className="assessment-student-codes">{run.student_codes.map(code => <li key={code}>{code}</li>)}</ul>
      </details>
      <div className="stack">
        <h2>Приём работ</h2>
        <label>Загрузить PDF или фотографии
          <input type="file" accept="image/*,.pdf,application/pdf" multiple disabled={busy} onChange={event => {
            upload(Array.from(event.target.files ?? []))
            event.target.value = ''
          }} />
        </label>
        <button className="primary assessment-fit" type="button" disabled={busy || !run.copies.some(copy =>
          copy.state === 'assembled' && copy.reviews.some(review => review.status === 'waiting'))}
          onClick={() => void perform(async () => {
            await api.reviewAssessmentPapers(id, run.id)
            setRun(await api.getAssessmentPrintRun(id, run.id))
            setNotice('Разбор поставлен в очередь')
          })}>Проверить собранные работы</button>
        {inFlight && <p className="help" role="status">Работы обрабатываются в фоне.</p>}
      </div>
      {run.scans.length > 0 && <details>
        <summary>Загруженные листы · {run.scans.length}</summary>
        <ul className="plain stack assessment-paper-results">{run.scans.map(scan => <li key={scan.id}>
          <strong>{scan.short_code ?? 'QR не распознан'}</strong>
          <span>{scanLabels[scan.status]}{scan.student_code ? ` · Код ${scan.student_code}` : ''}</span>
          <div className="button-row">
            <button type="button" disabled={busy || scan.status === 'processing'} onClick={() => setEditing(scan.id)}>Уточнить</button>
            <button type="button" disabled={busy || scan.status === 'processing'} onClick={() => setRemoving(scan)}>Удалить снимок</button>
          </div>
          {editing === scan.id && <ScanEditor scan={scan} busy={busy} cancel={() => setEditing(undefined)}
            source={`/api/assessments/${id}/print-runs/${run.id}/scans/${scan.id}/image`}
            save={body => void perform(async () => {
              await api.correctAssessmentPaper(id, run.id, scan.id, body)
              setRun(await api.getAssessmentPrintRun(id, run.id))
              setEditing(undefined)
            })} />}
        </li>)}</ul>
      </details>}
      <details open={run.copies.some(copy => copy.received > 0)}>
        <summary>Работы · {run.copies.filter(copy => copy.state === 'assembled').length} из {run.copies.length} собрано</summary>
        <ul className="plain stack assessment-paper-results">{run.copies.map(copy => <li key={copy.number}>
          <strong>Экземпляр {copy.number} · Вариант {copy.variant}</strong>
          <span>{copyLabels[copy.state]} · {copy.received} из {copy.pages} листов
            {copy.student_code ? ` · Код ${copy.student_code}` : ''}
            {copy.continuations ? ` · Продолжений ${copy.continuations}` : ''}</span>
          {copy.reviews.map(review => <div key={review.page_id} className="assessment-paper-review">
            <p>{reviewLabels[review.status]}</p>
            {review.report && (review.report.tasks.length === 0
              ? <p>{review.report.message || 'Решение на листе не распознано.'}</p>
              : review.report.tasks.map(task => <div key={task.task_id}>
                <strong>Задание {task.task_id}</strong>
                <p>{task.completeness === 'incomplete' ? 'Решение не закончено' :
                  task.result === 'not_assessed' ? 'Нужна проверка учителем' :
                    task.result === 'first_error_found' ? 'Есть ошибка в решении' : 'Ошибок не найдено'}</p>
                {task.first_error && <>
                  <MathText text={task.first_error.wrong_latex} formula />
                  <p>{task.first_error.rule} · {task.first_error.explanation}</p>
                  <MathText text={task.first_error.corrected_latex} formula />
                </>}
                {task.uncheckable_reason && <p>{task.uncheckable_reason}</p>}
              </div>))}
          </div>)}
        </li>)}</ul>
      </details>
    </>}
    {busy && <p role="status" className="help">Выполняем действие…</p>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert" className="notice danger">{error}</p>}
    {run && removing && <ConfirmDialog close={() => setRemoving(undefined)} value={{
      title: 'Удалить снимок?', body: <p>Лист можно будет загрузить повторно.</p>, destructive: true, label: 'Удалить',
      confirm: () => void perform(async () => {
        await api.deleteAssessmentPaper(id, run.id, removing.id)
        setRun(await api.getAssessmentPrintRun(id, run.id))
      }),
    }} />}
  </section>
}
