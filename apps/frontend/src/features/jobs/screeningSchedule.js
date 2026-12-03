/**
 * Screenings start at least this many minutes ahead: the AI interviewer
 * prepares its spoken greeting before it joins. Same rule as core-api
 * (SCREENING_MIN_LEAD_MINUTES).
 */
export const MIN_LEAD_MINUTES = 5

/**
 * An AI screening lasts at most 30 minutes (Bug 53). Same rule as core-api
 * (SCREENING_DURATION_OPTIONS).
 */
export const SCREENING_DURATION_MINUTES = 30
export const SCREENING_DURATION_OPTIONS = Object.freeze([SCREENING_DURATION_MINUTES])
