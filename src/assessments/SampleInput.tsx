import { useRef, useState } from 'react'
import type { PilotApi } from '../pilot/api/client'
import type { SampleTask } from './types'
import { assessmentError } from './errors'

const MAX_FILES = 6
const MAX_BYTES = 15 * 1024 * 1024
const ACCEPTED = /\.(pdf|jpe?g|png)$/i

export function SampleInput({ api, sample, onChange, disabled, onReading }: {
  api: PilotApi
  sample: SampleTask[]
  onChange: (value: SampleTask[]) => void
  disabled: boolean
  onReading: (value: boolean) => void
}) {
  const [files, setFiles] = useState<File[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const uploadKey = useRef<string | null>(null)

  function chooseFiles(next: File[]) {
    setError('')
    if (next.length > MAX_FILES || next.some(file => !ACCEPTED.test(file.name)) ||
        next.reduce((bytes, file) => bytes + file.size, 0) > MAX_BYTES) {
      setError('Выберите JPG, PNG или PDF. Максимум 6 страниц и 15 МБ суммарно.')
      return
    }
    setFiles(next)
    uploadKey.current = null
  }

  function moveFile(index: number, offset: number) {
    const reordered = [...files]
    const target = index + offset
    reordered[index] = files[target]
    reordered[target] = files[index]
    chooseFiles(reordered)
  }

  async function extract(restart = false) {
    if (!files.length || pending) return
    if (sample.some(task => task.condition.trim()) && !window.confirm('Заменить текущий список заданий заданиями из файлов?')) return
    setPending(true)
    onReading(true)
    setWarnings([])
    setError('')
    if (restart) uploadKey.current = null
    uploadKey.current ??= crypto.randomUUID()
    try {
      const result = await api.extractAssessmentSample(files, uploadKey.current)
      onChange(result.sample)
      setWarnings(result.warnings)
      uploadKey.current = null
    } catch (failure) {
      setError(assessmentError(failure))
    } finally {
      setPending(false)
      onReading(false)
    }
  }

  function edit(index: number, condition: string) {
    onChange(sample.map((task, position) => position === index ? { ...task, condition } : task))
  }

  return <section className="assessment-sample stack" aria-labelledby="sample-title">
    <div className="assessment-heading-stack">
      <h3 id="sample-title">Исходные задания</h3>
      <p className="help">Загрузите JPG, PNG или PDF. До 6 страниц и 15 МБ суммарно.</p>
    </div>
    <div className="assessment-upload stack">
      <label className="assessment-file-label">
        <span>Выбрать файлы</span>
        <input type="file" aria-label="Загрузить образец" accept="image/jpeg,image/png,application/pdf,.jpg,.jpeg,.png,.pdf" multiple
          disabled={disabled || pending} onChange={event => {
            const chosen = Array.from(event.target.files ?? [])
            if (chosen.length) chooseFiles([...files, ...chosen])
            event.target.value = ''
          }} />
      </label>
      {files.length > 0 && <ol className="assessment-file-list plain">
        {files.map((file, index) => <li key={`${file.name}:${file.lastModified}:${index}`}>
          <strong>{index + 1}. {file.name}</strong>
          <div className="assessment-file-actions">
            {files.length > 1 && <>
              <button type="button" disabled={disabled || pending || index === 0}
                aria-label={`Переместить файл ${index + 1} вверх`} onClick={() => moveFile(index, -1)}>↑</button>
              <button type="button" disabled={disabled || pending || index === files.length - 1}
                aria-label={`Переместить файл ${index + 1} вниз`} onClick={() => moveFile(index, 1)}>↓</button>
            </>}
            <button type="button" disabled={disabled || pending} aria-label={`Убрать файл ${index + 1}`}
              onClick={() => chooseFiles(files.filter((_, position) => position !== index))}>×</button>
          </div>
        </li>)}
      </ol>}
      {files.length > 0 && <button className="assessment-fit" type="button" disabled={disabled || pending}
        onClick={() => void extract()}>{pending ? 'Распознаём…' : 'Распознать задания'}</button>}
      {pending && <p className="help" role="status">Читаем образец. Это может занять около минуты.</p>}
      {error && <div className="notice danger" role="alert">
        <p>{error}</p>
        {uploadKey.current && <button type="button" className="assessment-fit" disabled={disabled || pending}
          onClick={() => void extract(true)}>Распознать заново</button>}
      </div>}
    </div>
    {warnings.length > 0 && <div className="notice" role="status">{warnings.map((warning, index) => <p key={index}>{warning}</p>)}</div>}
    {sample.length > 0 && <p className="help">Сверьте условия с образцом. При необходимости поправьте текст или формулы.</p>}
    {sample.map((task, index) => <div className="assessment-sample-task" key={index}>
      <label>Условие задания {index + 1}
        <textarea required maxLength={1600} rows={3} value={task.condition} disabled={disabled || pending}
          onChange={event => edit(index, event.target.value)} />
      </label>
      <button type="button" className="subtle" disabled={disabled || pending} aria-label={`Убрать задание ${index + 1}`}
        onClick={() => onChange(sample.filter((_, position) => position !== index))}>Убрать</button>
    </div>)}
    {sample.length < 20 && <button type="button" className="assessment-fit" disabled={disabled || pending}
      onClick={() => onChange([...sample, { condition: '' }])}>{sample.length ? 'Добавить условие' : 'Ввести условие вручную'}</button>}
  </section>
}
