import { apiRequest } from '../../lib/api/client'

// Public candidate feedback form (no login; the token in the link is the access).
export async function fetchFeedbackForm(token) {
  return apiRequest(`/api/v1/public/feedback/${encodeURIComponent(token)}`, {
    method: 'GET',
    skipAuthRetry: true,
  })
}

export async function submitFeedback(token, payload) {
  return apiRequest(`/api/v1/public/feedback/${encodeURIComponent(token)}`, {
    method: 'POST',
    body: payload,
    skipAuthRetry: true,
  })
}
