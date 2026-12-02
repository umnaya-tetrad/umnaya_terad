import type {
  AnalysisTarget, BundleHistory, Check, Checks, Events, EventsAccepted, InputTarget, Job, Login, Mutation,
  PhotoOrder, ReviewWrite, Session, StaffCheck, StaffChecks, Submit, Summary, SummaryHistory, Title, VersionCreate,
} from './contract'
import { ApiError } from './errors'
import type {
  Assessment, AssessmentCreateRequest, AssessmentDocument, AssessmentPlanPreview, AssessmentPlanRequest,
  AssessmentSample, AssessmentSummary, AssessmentTopic, PrintRun, PrintRunSummary,
} from '../../assessments/types'

type Payload = AnalysisTarget | InputTarget | PhotoOrder | ReviewWrite | Submit | Title | VersionCreate
export type Action = { method: 'POST' | 'PATCH' | 'DELETE' | 'PUT'; path: string; body?: Payload | File }
export type Guard = { key: string; revision: number | null }

const checks = '/checks'
const assessments = '/assessments'
const path = (root: string, id: string) => `/${root}/${encodeURIComponent(id)}`
const check = (id: string) => path('checks', id)
const notebook = (id: string) => path('notebooks', id)
const bundle = (id: string) => path('bundles', id)
const draft = (id: string) => path('input-versions', id)
const task = (id: string) => path('tasks', id)
const post = (path: string, body?: Payload | File): Action => ({ method: 'POST', path, body })
const remove = (path: string): Action => ({ method: 'DELETE', path })

const photoTypes: Record<string, string> = {
  jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', webp: 'image/webp',
  heic: 'image/heic', heif: 'image/heif',
}

function photoUploadFile(file: File) {
  // Some galleries (including Chrome on Windows for HEIC) omit the MIME hint.
  // The server still validates the actual bytes, format and image dimensions.
  if (file.type && file.type !== 'application/octet-stream') return file
  const extension = /\.(jpe?g|png|webp|heic|heif)$/i.exec(file.name)?.[1].toLowerCase()
  const type = extension && photoTypes[extension]
  return type ? new File([file], file.name, { type, lastModified: file.lastModified }) : file
}

export const actions = {
  createCheck: (body: Title) => post(checks, body),
  deleteCheck: (id: string) => remove(check(id)),
  createNotebook: (id: string) => post(`${check(id)}/notebooks`),
  deleteNotebook: (id: string) => remove(notebook(id)),
  createBundle: (id: string) => post(`${notebook(id)}/bundles`),
  deleteBundle: (id: string) => remove(bundle(id)),
  createInputVersion: (id: string, body: VersionCreate) => post(`${bundle(id)}/versions`, body),
  reorderPhotos: (id: string, body: PhotoOrder): Action => ({ method: 'PATCH', path: draft(id), body }),
  discardDraft: (id: string) => remove(draft(id)),
  // Normalize before Intents fingerprints the payload, so an explicit MIME and
  // the same inferred hint replay the same upload after a lost response.
  uploadPhoto: (id: string, file: File) => post(`${draft(id)}/photos`, photoUploadFile(file)),
  deleteDraftPhoto: (id: string, photoId: string) => remove(`${draft(id)}/photos/${encodeURIComponent(photoId)}`),
  submitBundle: (id: string, body: Submit) => post(`${bundle(id)}/submit`, body),
  retryBundle: (id: string, body: InputTarget) => post(`${bundle(id)}/retry`, body),
  skipBundle: (id: string, body: InputTarget) => post(`${bundle(id)}/skip`, body),
  deleteTask: (id: string) => remove(task(id)),
  saveReview: (id: string, body: ReviewWrite): Action => ({ method: 'PUT', path: `${task(id)}/review`, body }),
  skipTask: (id: string, body: AnalysisTarget) => post(`${task(id)}/skip`, body),
  beginCompletion: (id: string) => post(`${check(id)}/begin-completion`),
  finalizeCheck: (id: string) => post(`${check(id)}/finalize`),
  refreshSummary: (id: string) => post(`${check(id)}/summary/refresh`),
  retrySummary: (id: string) => post(`${check(id)}/summary/retry`),
}

export class PilotApi {
  constructor(private readonly transport: typeof fetch = fetch, private readonly onUnauthorized?: () => void) {}

  private async request(path: string, init?: RequestInit, quiet401 = false) {
    const response = await this.transport.call(globalThis, `/api${path}`, { credentials: 'same-origin', cache: 'no-store', ...init })
    if (response.ok) return response

    if (response.status === 401 && !quiet401) this.onUnauthorized?.()
    const detail = await response.json().catch(() => null)
    throw new ApiError(response.status, detail?.error)
  }

  private async json<T>(path: string, init?: RequestInit, quiet401?: boolean): Promise<T> {
    return (await this.request(path, init, quiet401)).json()
  }

  login(body: Login) {
    return this.json<Session>('/auth/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    }, true)
  }

  getSession(signal?: AbortSignal) { return this.json<Session>('/auth/session', { signal }, true) }

  async logout() { await this.request('/auth/logout', { method: 'POST' }) }

  listAssessmentTopics(signal?: AbortSignal) {
    return this.json<AssessmentTopic[]>(`${assessments}/catalog`, { signal })
  }

  listAssessments(signal?: AbortSignal) { return this.json<AssessmentSummary[]>(assessments, { signal }) }

  getAssessment(id: string, signal?: AbortSignal) {
    return this.json<Assessment>(path('assessments', id), { signal })
  }

  planAssessment(body: AssessmentPlanRequest) {
    return this.json<AssessmentPlanPreview>(`${assessments}/plan`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
  }

  createAssessment(body: AssessmentCreateRequest, key: string) {
    return this.assessmentMutation(assessments, 'POST', body, key)
  }

  extractAssessmentSample(files: File[], key: string) {
    const body = new FormData()
    files.forEach(file => body.append('files', file))
    return this.json<AssessmentSample>(`${assessments}/sample/extract`, {
      method: 'POST', headers: { 'Idempotency-Key': key }, body,
    })
  }

  editAssessmentTask(id: string, variantId: string, taskId: string, body: { condition: string; answer: string }, revision: number, key: string) {
    const taskPath = `${path('assessments', id)}/variants/${encodeURIComponent(variantId)}/tasks/${encodeURIComponent(taskId)}`
    return this.assessmentMutation(taskPath, 'PATCH', body, key, revision)
  }

  replaceAssessmentTask(id: string, variantId: string, taskId: string, body: { instruction: string; scope: 'variant' | 'all' }, revision: number, key: string) {
    const taskPath = `${path('assessments', id)}/variants/${encodeURIComponent(variantId)}/tasks/${encodeURIComponent(taskId)}`
    return this.assessmentMutation(`${taskPath}/replace`, 'POST', body, key, revision)
  }

  reorderAssessment(id: string, positionIds: string[], revision: number, key: string) {
    return this.assessmentMutation(`${path('assessments', id)}/order`, 'PUT', { position_ids: positionIds }, key, revision)
  }

  async getAssessmentPdf(id: string, document: AssessmentDocument, revision: number) {
    const response = await this.request(`${path('assessments', id)}/pdf/${document}?revision=${revision}`)
    return response.blob()
  }

  assessmentPaperCapability(signal?: AbortSignal) {
    return this.json<{ enabled: boolean }>(`${assessments}/print/capability`, { signal })
  }

  listAssessmentPrintRuns(id: string, signal?: AbortSignal) {
    return this.json<PrintRunSummary[]>(`${path('assessments', id)}/print-runs`, { signal })
  }

  getAssessmentPrintRun(id: string, run: string, signal?: AbortSignal) {
    return this.json<PrintRun>(`${path('assessments', id)}/print-runs/${encodeURIComponent(run)}`, { signal })
  }

  createAssessmentPrintRun(id: string, body: { copies: number; spares: number }, revision: number, key: string) {
    return this.json<{ id: string }>(`${path('assessments', id)}/print-runs`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'If-Match': `"${revision}"`, 'Idempotency-Key': key },
      body: JSON.stringify(body),
    })
  }

  async assessmentPaperPdf(id: string, run: string, part: 'main' | 'spares') {
    return (await this.request(`${path('assessments', id)}/print-runs/${encodeURIComponent(run)}/pdf?part=${part}`)).blob()
  }

  async addAssessmentSpares(id: string, run: string, count: number, key: string) {
    const response = await this.request(`${path('assessments', id)}/print-runs/${encodeURIComponent(run)}/spares`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify({ count }),
    })
    return response.blob()
  }

  uploadAssessmentPapers(id: string, run: string, files: File[]) {
    const body = new FormData()
    files.forEach(file => body.append('files', file))
    return this.json<{ matched_qr: number; needs_review: number; duplicates: number }>(
      `${path('assessments', id)}/print-runs/${encodeURIComponent(run)}/scans`, { method: 'POST', body },
    )
  }

  async correctAssessmentPaper(id: string, run: string, scan: string, body: {
    page_code?: string; student_code: string; task_number?: number; continuation_number?: number
  }) {
    await this.request(`${path('assessments', id)}/print-runs/${encodeURIComponent(run)}/scans/${encodeURIComponent(scan)}`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
  }

  async deleteAssessmentPaper(id: string, run: string, scan: string) {
    await this.request(`${path('assessments', id)}/print-runs/${encodeURIComponent(run)}/scans/${encodeURIComponent(scan)}`, {
      method: 'DELETE',
    })
  }

  async reviewAssessmentPapers(id: string, run: string) {
    await this.request(`${path('assessments', id)}/print-runs/${encodeURIComponent(run)}/review`, { method: 'POST' })
  }

  private assessmentMutation(url: string, method: 'POST' | 'PATCH' | 'PUT', body: object, key: string, revision?: number) {
    const headers = new Headers({ 'Content-Type': 'application/json', 'Idempotency-Key': key })
    if (revision !== undefined) headers.set('If-Match', `"${revision}"`)
    return this.json<Assessment>(url, { method, headers, body: JSON.stringify(body) })
  }

  listChecks(cursor?: string, signal?: AbortSignal) {
    const params = new URLSearchParams({ limit: '30' })
    if (cursor) params.set('cursor', cursor)
    return this.json<Checks>(`${checks}?${params}`, { signal })
  }

  listStaffChecks({ ownerLogin, cursor, signal }: {
    ownerLogin?: string; cursor?: string; signal?: AbortSignal
  }) {
    const params = new URLSearchParams({ limit: '30' })
    if (cursor) params.set('cursor', cursor)
    if (ownerLogin) params.set('owner_login', ownerLogin)
    return this.json<StaffChecks>(`/staff/checks?${params}`, { signal })
  }

  getStaffCheck(id: string, signal?: AbortSignal) {
    return this.json<StaffCheck>(`/staff/checks/${encodeURIComponent(id)}`, { signal })
  }

  getBundleHistory(id: string, signal?: AbortSignal) {
    return this.json<BundleHistory>(`/bundles/${encodeURIComponent(id)}/history`, { signal })
  }

  getSummaryHistory(id: string, signal?: AbortSignal) {
    return this.json<SummaryHistory>(`${check(id)}/summary/history`, { signal })
  }

  async getCheck(id: string, signal?: AbortSignal): Promise<Check> {
    const response = await this.request(check(id), { signal })
    const result: Check = await response.json()
    const tag = response.headers.get('ETag')
    if (tag !== `"${result.revision}"`) throw new ApiError(502)
    return result
  }

  getJob(id: string, signal?: AbortSignal) { return this.json<Job>(path('jobs', id), { signal }) }

  getSummary(id: string, signal?: AbortSignal) {
    return this.json<Summary>(`${check(id)}/summary`, { signal })
  }

  async getPhoto(id: string, signal?: AbortSignal) {
    return (await this.request(path('assets', id), { signal })).blob()
  }

  events(events: Events, keepalive: boolean, signal?: AbortSignal) {
    return this.json<EventsAccepted>('/events', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(events), keepalive, signal,
    }, true)
  }

  mutate(action: Action, guard: Guard, signal?: AbortSignal) {
    const headers = new Headers({ 'Idempotency-Key': guard.key })
    if (guard.revision !== null) headers.set('If-Match', `"${guard.revision}"`)
    let body: BodyInit | undefined
    if (action.body instanceof File) {
      const form = new FormData()
      form.set('file', photoUploadFile(action.body))
      body = form
    } else if (action.body !== undefined) {
      headers.set('Content-Type', 'application/json')
      body = JSON.stringify(action.body)
    }
    return this.json<Mutation>(action.path, { method: action.method, headers, body, signal })
  }
}
