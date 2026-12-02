import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../pilot/api/errors'
import type { PilotApi } from '../pilot/api/client'
import { AssessmentEditor } from './AssessmentEditor'
import { SampleInput } from './SampleInput'
import { assessmentError } from './errors'
import type {
  Assessment, AssessmentPlanPreview, AssessmentPlanRequest, AssessmentSummary, AssessmentTopic, Difficulty, SampleTask, TopicId,
} from './types'
import './workspace.css'

const levels: { value: Difficulty; label: string }[] = [
  { value: 'basic', label: 'Базовый' }, { value: 'standard', label: 'Обычный' }, { value: 'advanced', label: 'Повышенный' },
]
const dates = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium' })

type ApprovedPlan = { request: AssessmentPlanRequest; count: number; preview: AssessmentPlanPreview }

function amountOfVariants(count: number) {
  if (count === 1) return '1 вариант'
  if (count >= 2 && count <= 4) return `${count} варианта`
  return `${count} вариантов`
}

function Setup({ api, created, open, back }: {
  api: PilotApi; created: (value: Assessment) => void; open: (id: string) => void; back: () => void
}) {
  const [topics, setTopics] = useState<AssessmentTopic[] | null>(null)
  const [topicError, setTopicError] = useState('')
  const [saved, setSaved] = useState<AssessmentSummary[] | null>(null)
  const [savedError, setSavedError] = useState('')
  const [loadVersion, setLoadVersion] = useState(0)
  const [mode, setMode] = useState<'topic' | 'sample'>('topic')
  const [grade, setGrade] = useState(9)
  const [topic, setTopic] = useState<TopicId | 'typed' | ''>('')
  const [topicText, setTopicText] = useState('')
  const [title, setTitle] = useState('')
  const [duration, setDuration] = useState('45')
  const [difficulty, setDifficulty] = useState<Difficulty>('standard')
  const [variants, setVariants] = useState('15')
  const [autoCount, setAutoCount] = useState(true)
  const [taskCount, setTaskCount] = useState('5')
  const [sample, setSample] = useState<SampleTask[]>([])
  const [reading, setReading] = useState(false)
  const [pending, setPending] = useState<'plan' | 'create' | null>(null)
  const [error, setError] = useState('')
  const [review, setReview] = useState<ApprovedPlan | null>(null)
  const [needsNewRequest, setNeedsNewRequest] = useState(false)
  const createKey = useRef<string | null>(null)
  const reviewHeading = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    const request = new AbortController()
    void api.listAssessmentTopics(request.signal).then(result => {
      if (!request.signal.aborted) { setTopics(result); setTopicError('') }
    }, failure => {
      if (!request.signal.aborted) setTopicError(assessmentError(failure))
    })
    void api.listAssessments(request.signal).then(result => {
      if (!request.signal.aborted) { setSaved(result); setSavedError('') }
    }, failure => {
      if (!request.signal.aborted) setSavedError(assessmentError(failure))
    })
    return () => request.abort()
  }, [api, loadVersion])

  useEffect(() => {
    if (review) reviewHeading.current?.focus()
  }, [review])

  const selectable = topics?.filter(item => item.grades.includes(grade)) ?? []
  const busy = pending !== null || reading

  function chooseMode(next: 'topic' | 'sample') {
    setMode(next)
    setError('')
    if (next === 'topic' && grade > 9) setGrade(9)
  }

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setError('')
    if (mode === 'sample' && (!sample.length || sample.some(item => !item.condition.trim()))) {
      setError('Распознайте образец или добавьте хотя бы одно условие вручную.')
      return
    }
    if (mode === 'topic' && !topic) {
      setError('Выберите тему работы.')
      return
    }
    const request: AssessmentPlanRequest = { grade, difficulty, duration_minutes: Number(duration) }
    if (mode === 'sample') {
      if (title.trim()) request.topic_text = title.trim()
      request.sample = sample.map(item => ({ ...item, condition: item.condition.trim() }))
    } else {
      if (topic === 'typed') request.topic_text = topicText.trim()
      else if (topic) request.topic_id = topic
      if (!autoCount) request.task_count = Number(taskCount)
    }
    setPending('plan')
    try {
      const preview = await api.planAssessment(request)
      createKey.current = null
      setNeedsNewRequest(false)
      setReview({ request, preview, count: Number(variants) })
    } catch (failure) {
      setError(assessmentError(failure))
    } finally {
      setPending(null)
    }
  }

  async function generate() {
    if (!review || busy) return
    if (needsNewRequest) {
      createKey.current = null
      setNeedsNewRequest(false)
    }
    createKey.current ??= crypto.randomUUID()
    setPending('create')
    setError('')
    try {
      const result = await api.createAssessment({
        request: review.request, plan_fingerprint: review.preview.plan_fingerprint, variant_count: review.count,
      }, createKey.current)
      created(result)
    } catch (failure) {
      if (failure instanceof ApiError && failure.message === 'assessment_generation_unconfirmed') setNeedsNewRequest(true)
      setError(assessmentError(failure))
    } finally {
      setPending(null)
    }
  }

  function reviewBack() {
    setError('')
    setReview(null)
  }

  const plan = review?.preview.plan

  return <section className="assessment-workspace stack">
    <button className="back" disabled={pending === 'create'} onClick={back}>Мои проверки</button>
    <header className="sheet assessment-hero">
      <h1>Составить работу</h1>
      <p>Подготовьте варианты для класса и отдельный лист с ответами.</p>
    </header>
    <form className="sheet stack assessment-form" hidden={!!review} onSubmit={event => void prepare(event)}>
      <h2>Настройки работы</h2>
      <div className="assessment-modes" role="group" aria-label="Источник работы">
        <button type="button" aria-label="По теме" aria-pressed={mode === 'topic'} disabled={busy} onClick={() => chooseMode('topic')}>
          <strong>По теме</strong><span>Выбрать тему из каталога</span>
        </button>
        <button type="button" aria-label="По образцу" aria-pressed={mode === 'sample'} disabled={busy} onClick={() => chooseMode('sample')}>
          <strong>По образцу</strong><span>Загрузить фото или PDF</span>
        </button>
      </div>
      <div className="assessment-fields assessment-fields--source">
        <label>Класс
          <select value={grade} disabled={busy} onChange={event => {
            setGrade(Number(event.target.value)); setTopic('')
          }}>
            {(mode === 'sample' ? [7, 8, 9, 10, 11] : [7, 8, 9]).map(value => <option key={value} value={value}>{value} класс</option>)}
          </select>
        </label>
        {mode === 'topic' ? <label>Тема
          <select required disabled={busy || !topics} value={topic} onChange={event => setTopic(event.target.value as typeof topic)}>
            <option value="">{topics ? 'Выберите тему' : 'Загружаем темы…'}</option>
            {selectable.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}
            <option value="typed">Ввести название темы</option>
          </select>
        </label> : <label>Название работы
          <input value={title} maxLength={160} disabled={busy} placeholder="Например, уравнения и неравенства"
            onChange={event => setTitle(event.target.value)} />
        </label>}
      </div>
      {mode === 'topic' && topicError && <div className="notice danger" role="alert">
        <p>{topicError}</p><button type="button" onClick={() => setLoadVersion(value => value + 1)}>Обновить список тем</button>
      </div>}
      {mode === 'topic' && topic === 'typed' && <label>Введите тему
        <input required value={topicText} maxLength={160} placeholder="Например, квадратные уравнения" disabled={busy}
          onChange={event => setTopicText(event.target.value)} />
        <span className="help">Сейчас поддерживаются названия и синонимы тем из каталога.</span>
      </label>}
      {mode === 'sample' && <SampleInput api={api} sample={sample} onChange={setSample}
        disabled={pending !== null} onReading={setReading} />}
      <div className="assessment-fields assessment-fields--settings">
        <label>Время, мин
          <input required type="number" min="1" max="180" inputMode="numeric" value={duration} disabled={busy}
            onChange={event => setDuration(event.target.value)} />
        </label>
        <label>Сложность
          <select value={difficulty} disabled={busy} onChange={event => setDifficulty(event.target.value as Difficulty)}>
            {levels.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <label>Число вариантов
          <input required type="number" min="1" max="15" inputMode="numeric" value={variants} disabled={busy}
            onChange={event => setVariants(event.target.value)} />
        </label>
      </div>
      {mode === 'topic' && <div className="assessment-count">
        <label className="assessment-checkbox"><input type="checkbox" checked={autoCount} disabled={busy}
          onChange={event => setAutoCount(event.target.checked)} /> Подобрать число заданий</label>
        {!autoCount && <label>Заданий на вариант
          <input required type="number" min="1" max="20" inputMode="numeric" value={taskCount} disabled={busy}
            onChange={event => setTaskCount(event.target.value)} />
        </label>}
      </div>}
      {!review && error && <p className="notice danger" role="alert">{error}</p>}
      <button className="primary assessment-fit" disabled={busy || (mode === 'topic' && !topics)} type="submit">
        {pending === 'plan' ? 'Готовим план…' : 'Показать план'}
      </button>
    </form>
    {review && plan && <section className="sheet stack assessment-plan">
      <h2 tabIndex={-1} ref={reviewHeading}>Состав работы</h2>
      <p>{plan.title} · {plan.request.grade} класс</p>
      <dl className="assessment-plan-metrics">
        <div><dt>Варианты</dt><dd>{review.count}</dd></div>
        <div><dt>Заданий в варианте</dt><dd>{plan.task_count}</dd></div>
        <div><dt>Оценка времени</dt><dd>{plan.estimated_minutes} мин</dd></div>
      </dl>
      {plan.topic_id !== 'sample' && <div className="assessment-levels" aria-label="Распределение заданий по сложности">
        {levels.filter(item => plan.distribution[item.value] > 0).map(item =>
          <span key={item.value}>{item.label} · {plan.distribution[item.value]}</span>)}
      </div>}
      {plan.warnings.length > 0 && <div className="notice">{plan.warnings.map(warning => <p key={warning}>{warning}</p>)}</div>}
      {pending === 'create' && <div className="notice assessment-wait" role="status">
        <strong>Составляем варианты</strong>
        <p className="help">{plan.topic_id === 'sample' ? 'Обработка образца и создание вариантов могут занять несколько минут.' : 'Как только варианты будут готовы, откроется предпросмотр.'}</p>
      </div>}
      {error && <p className="notice danger" role="alert">{error}</p>}
      <div className="button-row">
        <button className="primary" disabled={busy} onClick={() => void generate()}>
          {needsNewRequest ? 'Начать новую генерацию' : `Создать ${amountOfVariants(review.count)}`}
        </button>
        <button disabled={busy} onClick={reviewBack}>Изменить параметры</button>
      </div>
    </section>}
    {!review && <section className="stack assessment-history" aria-labelledby="assessment-history">
      <h2 id="assessment-history">Сохранённые работы</h2>
      {savedError && <div className="notice danger" role="alert"><p>{savedError}</p>
        <button onClick={() => setLoadVersion(value => value + 1)}>Обновить список работ</button>
      </div>}
      {!saved && !savedError && <p role="status" className="help">Загружаем работы…</p>}
      {saved?.length === 0 && <p className="sheet">Здесь появятся созданные работы.</p>}
      {!!saved?.length && <ul className="plain stack">{saved.map(item => <li key={item.id}>
        <button className="row-card" disabled={busy} onClick={() => open(item.id)}>
          <strong>{item.title}</strong>
          <span>{item.grade} класс · {amountOfVariants(item.variant_count)} · {dates.format(new Date(item.updated_at))}</span>
        </button>
      </li>)}</ul>}
    </section>}
  </section>
}

function EditorResource({ id, initial, api, back }: {
  id: string; initial: Assessment | null; api: PilotApi; back: () => void
}) {
  const [assessment, setAssessment] = useState(initial)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  useEffect(() => {
    if (initial) return
    const request = new AbortController()
    void api.getAssessment(id, request.signal).then(result => {
      if (!request.signal.aborted) setAssessment(result)
    }, failure => {
      if (!request.signal.aborted) setError(assessmentError(failure))
    })
    return () => request.abort()
  }, [api, id, initial, version])

  if (assessment) return <div className="assessment-workspace assessment-workspace--editor">
    <AssessmentEditor assessment={assessment} api={api} onChange={setAssessment} back={back} />
  </div>
  return <section className="stack assessment-workspace">
    <button className="back" onClick={back}>К списку работ</button>
    {error ? <div className="sheet stack" role="alert"><p>{error}</p><button onClick={() => {
      setError(''); setVersion(value => value + 1)
    }}>Попробовать ещё раз</button></div> : <p role="status">Открываем работу…</p>}
  </section>
}

export default function AssessmentWorkspace({ api, assessmentId, open, back }: {
  api: PilotApi; assessmentId: string | null; open: (id: string | null) => void; back: () => void
}) {
  const [latest, setLatest] = useState<Assessment | null>(null)
  if (assessmentId) return <EditorResource key={assessmentId} id={assessmentId} initial={latest?.id === assessmentId ? latest : null}
    api={api} back={() => { setLatest(null); open(null) }} />
  return <Setup api={api} open={id => { setLatest(null); open(id) }} back={back}
    created={assessment => { setLatest(assessment); open(assessment.id) }} />
}
