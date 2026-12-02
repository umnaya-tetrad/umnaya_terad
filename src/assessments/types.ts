export type Difficulty = 'basic' | 'standard' | 'advanced'
export type TopicId = 'linear_equations' | 'linear_systems' | 'quadratic_equations'
type PlanTopicId = TopicId | 'sample' | 'free'

export type AssessmentTopic = { id: TopicId; title: string; grades: number[]; aliases: string[] }
export type TopicSelection = { topic_id?: TopicId; topic_text?: string; task_count?: number }
export type SampleTask = { condition: string; guidance?: string | null }
export type AssessmentPlanRequest = TopicSelection & {
  grade: number
  duration_minutes: number
  difficulty: Difficulty
  sample?: SampleTask[]
  topics?: TopicSelection[]
}
export type AssessmentPlan = {
  request: AssessmentPlanRequest
  title: string
  topic_id: PlanTopicId | 'multi'
  positions: { id: string; topic_id: PlanTopicId; topic_ref?: string; difficulty: Difficulty; minutes: number; skill: string }[]
  task_count: number
  distribution: Record<Difficulty, number>
  estimated_minutes: number
  reserve_minutes: number
  warnings: string[]
  topic_breakdown?: { id: string; title: string; task_count: number }[]
}

export type AssessmentPlanPreview = { plan: AssessmentPlan; plan_fingerprint: string }
export type AssessmentCreateRequest = {
  request: AssessmentPlanRequest; plan_fingerprint: string; variant_count: number
}
export type AssessmentTask = {
  id: string; position_id: string; condition: string; answer: string
  source?: 'local' | 'llm' | null
  template?: string | null
}
export type AssessmentVariant = { id: string; number: number; tasks: AssessmentTask[] }
export type Assessment = {
  id: string; revision: number; plan: AssessmentPlan; variants: AssessmentVariant[]
  created_at: string; updated_at: string
}
export type AssessmentSummary = {
  id: string; revision: number; title: string; grade: number; task_count: number
  variant_count: number; created_at: string; updated_at: string
}
export type AssessmentDocument = 'student' | 'key'
export type AssessmentSample = { sample: SampleTask[]; warnings: string[] }

export type PrintRunSummary = {
  id: string; source_revision: number; copies: number; has_spares: boolean; created_at: string
}
export type PaperScan = {
  id: string; page_id: string | null; short_code: string | null; copy_number: number | null
  variant_number: number | null; page_number: number | null; student_code: string | null; task_number: number | null; continuation_number: number | null
  status: 'queued' | 'processing' | 'matched' | 'needs_review'; reason: string | null
}
type PaperReview = {
  page_id: string; status: 'waiting' | 'queued' | 'processing' | 'ready' | 'failed'; reason: string | null
  report: {
    message: string
    tasks: {
      task_id: string; result: 'all_steps_correct' | 'first_error_found' | 'not_assessed'
      completeness: 'complete' | 'incomplete' | 'unknown'; completeness_note: string; uncheckable_reason: string
      first_error: { wrong_latex: string; rule: string; explanation: string; corrected_latex: string } | null
    }[]
  } | null
}
export type PrintRun = {
  id: string; source_revision: number; has_spares: boolean; student_codes: string[]; scans: PaperScan[]
  copies: {
    number: number; variant: number; student_code: string | null; pages: number; received: number; continuations: number
    state: 'assembled' | 'incomplete' | 'conflict'; reviews: PaperReview[]
  }[]
}
