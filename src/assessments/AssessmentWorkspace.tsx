import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../pilot/api/errors'
import type { PilotApi } from '../pilot/api/client'
import { AssessmentEditor } from './AssessmentEditor'
import { SampleInput } from './SampleInput'
import { assessmentError } from './errors'
import type {
  Assessment, AssessmentPlanPreview, AssessmentPlanRequest, AssessmentSummary, AssessmentTopic, Difficulty, SampleTask, TopicId, TopicSelection,
} from './types'
import './workspace.css'

const levels: { value: Difficulty; label: string }[] = [
  { value: 'basic', label: 'Базовый' }, { value: 'standard', label: 'Обычный' }, { value: 'advanced', label: 'Повышенный' },
]
const dates = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium' })

type ApprovedPlan = { request: AssessmentPlanRequest; count: number; preview: AssessmentPlanPreview }
type TopicDraft = { id: number; choice: TopicId | 'typed' | ''; text: string; count: string }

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
  const [topicRows, setTopicRows] = useState<TopicDraft[]>([{ id: 1, choice: '', text: '', count: '' }])
  const [title, setTitle] = useState('')
  const [duration, setDuration] = useState('45')
  const [difficulty, setDifficulty] = useState<Difficulty>('standard')
  const [variants, setVariants] = useState('15')
  const [sample, setSample] = useState<SampleTask[]>([])
  const [reading, setReading] = useState(false)
  const [pending, setPending] = useState<'plan' | 'create' | null>(null)
  const [error, setError] = useState('')
  const [review, setReview] = useState<ApprovedPlan | null>(null)
  const [needsNewRequest, setNeedsNewRequest] = useState(false)
  const createKey = useRef<string | null>(null)
  const nextTopicId = useRef(2)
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
  }

  function updateTopic(id: number, patch: Partial<Omit<TopicDraft, 'id'>>) {
    setTopicRows(rows => rows.map(row => row.id === id ? { ...row, ...patch } : row))
  }

  function changeGrade(value: number) {
    setGrade(value)
    const available = topics?.filter(item => item.grades.includes(value)).map(item => item.id)
    setTopicRows(rows => rows.map(row => row.choice && row.choice !== 'typed' && !available?.includes(row.choice)
      ? { ...row, choice: '' } : row))
  }

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setError('')
    if (mode === 'sample' && (!sample.length || sample.some(item => !item.condition.trim()))) {
      setError('Распознайте образец или добавьте хотя бы одно условие вручную.')
      return
    }
    if (mode === 'topic' && topicRows.some(row => !row.choice || (row.choice === 'typed' && !row.text.trim()))) {
      setError('Выберите тему или введите название в каждой строке.')
      return
    }
    const request: AssessmentPlanRequest = { grade, difficulty, duration_minutes: Number(duration) }
    if (mode === 'sample') {
      if (title.trim()) request.topic_text = title.trim()
      request.sample = sample.map(item => ({ ...item, condition: item.condition.trim() }))
    } else {
      const selections = topicRows.map((row): TopicSelection => ({
        ...(row.choice === 'typed' ? { topic_text: row.text.trim() } : { topic_id: row.choice as TopicId }),
        ...(row.count ? { task_count: Number(row.count) } : {}),
      }))
      if (selections.length === 1) Object.assign(request, selections[0])
      else request.topics = selections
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
  const usesModel = plan?.positions.some(position => position.topic_id === 'sample' || position.topic_id === 'free')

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
          <strong>По теме</strong><span>Выбрать или ввести темы</span>
        </button>
        <button type="button" aria-label="По образцу" aria-pressed={mode === 'sample'} disabled={busy} onClick={() => chooseMode('sample')}>
          <strong>По образцу</strong><span>Загрузить фото или PDF</span>
        </button>
      </div>
      <div className="assessment-fields assessment-fields--source">
        <label>Класс
          <select value={grade} disabled={busy} onChange={event => changeGrade(Number(event.target.value))}>
            {[7, 8, 9, 10, 11].map(value => <option key={value} value={value}>{value} класс</option>)}
          </select>
        </label>
        {mode === 'sample' && <label>Название работы
          <input value={title} maxLength={160} disabled={busy} placeholder="Например, уравнения и неравенства"
            onChange={event => setTitle(event.target.value)} />
        </label>}
      </div>
      {mode === 'topic' && topicError && <div className="notice danger" role="alert">
        <p>{topicError}</p><button type="button" onClick={() => setLoadVersion(value => value + 1)}>Обновить список тем</button>
      </div>}
      {mode === 'topic' && <fieldset className="assessment-topic-group">
        <legend>Темы работы</legend>
        <p className="help">Оставьте число заданий пустым, чтобы мы подобрали его по времени работы.</p>
        {topicRows.map((row, index) => <div className="assessment-topic-card" key={row.id}>
          <label className="assessment-topic-choice">{topicRows.length === 1 ? 'Тема' : `Тема ${index + 1}`}
            <select required disabled={busy || !topics} value={row.choice}
              onChange={event => updateTopic(row.id, { choice: event.target.value as TopicDraft['choice'] })}>
              <option value="">{topics ? 'Выберите тему' : 'Загружаем темы…'}</option>
              {selectable.map(item => <option value={item.id} key={item.id}
                disabled={topicRows.some(other => other.id !== row.id && other.choice === item.id)}>{item.title}</option>)}
              <option value="typed">Своя тема</option>
            </select>
          </label>
          <label>Заданий на тему
            <input type="number" min="1" max="20" inputMode="numeric" placeholder="Авто" value={row.count}
              disabled={busy} onChange={event => updateTopic(row.id, { count: event.target.value })} />
          </label>
          {topicRows.length > 1 && <button className="assessment-topic-remove" type="button" disabled={busy}
            aria-label={`Убрать тему ${index + 1}`} onClick={() => setTopicRows(rows => rows.filter(item => item.id !== row.id))}>
            Убрать
          </button>}
          {row.choice === 'typed' && <label className="assessment-topic-text">Введите тему
            <input required value={row.text} maxLength={160} placeholder="Квадратные уравнения без Виета" disabled={busy}
              onChange={event => updateTopic(row.id, { text: event.target.value })} />
          </label>}
        </div>)}
        <button className="assessment-fit" type="button" disabled={busy || topicRows.length >= 20} onClick={() => {
          const id = nextTopicId.current++
          setTopicRows(rows => [...rows, { id, choice: '', text: '', count: '' }])
        }}>Добавить тему</button>
      </fieldset>}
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
      {plan.topic_breakdown && <div className="assessment-topic-breakdown">
        <h3>Заданий на тему</h3>
        <dl>{plan.topic_breakdown.map(item => <div key={item.id}>
          <dt>{item.title}</dt><dd>{item.task_count}</dd>
        </div>)}</dl>
      </div>}
      {plan.topic_id !== 'sample' && <div className="assessment-levels" aria-label="Распределение заданий по сложности">
        {levels.filter(item => plan.distribution[item.value] > 0).map(item =>
          <span key={item.value}>{item.label} · {plan.distribution[item.value]}</span>)}
      </div>}
      {plan.warnings.length > 0 && <div className="notice">{plan.warnings.map(warning => <p key={warning}>{warning}</p>)}</div>}
      {pending === 'create' && <div className="notice assessment-wait" role="status">
        <strong>Составляем варианты</strong>
        <p className="help">{usesModel ? 'Создание вариантов может занять несколько минут.' : 'Как только варианты будут готовы, откроется предпросмотр.'}</p>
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
