import { ApiError, errorText } from '../pilot/api/errors'

export function assessmentError(error: unknown) {
  if (error instanceof ApiError && error.status !== 401 && error.detail?.message) return error.detail.message
  return errorText(error)
}
