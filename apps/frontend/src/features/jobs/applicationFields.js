export function numericScore(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

/** Fit bands use 0–10; legacy rows may store 0–100. Round to 1 dp so display matches band lookup. */
export function normalizeMatchScore(score) {
  const value = numericScore(score)
  if (value == null) return null
  const onTenScale = value > 10 ? value / 10 : value
  return Math.round(onTenScale * 10) / 10
}

export const DEFAULT_FIT_LABELS = Object.freeze([
  Object.freeze({ id: 'strong', name: 'Strong', min_score: 8, max_score: 10 }),
  Object.freeze({ id: 'moderate', name: 'Moderate', min_score: 6, max_score: 7.9 }),
  Object.freeze({ id: 'weak', name: 'Weak', min_score: 0, max_score: 5.9 }),
])

function formatScoreBound(value) {
  return Number.isInteger(value) ? String(value) : Number(value).toFixed(1)
}

function rangesOverlap(aMin, aMax, bMin, bMax) {
  return aMin <= bMax && bMin <= aMax
}

export function normalizeFitLabels(value) {
  const source = Array.isArray(value) && value.length > 0 ? value : DEFAULT_FIT_LABELS
  const labels = []
  const seenIds = new Set()

  for (const item of source) {
    const name = typeof item?.name === 'string' ? item.name.trim() : ''
    const minScore = numericScore(item?.min_score)
    const maxScore = numericScore(item?.max_score)
    if (!name || minScore == null || maxScore == null) continue
    if (minScore < 0 || maxScore > 10 || minScore > maxScore) continue

    let id =
      typeof item?.id === 'string' && item.id.trim()
        ? item.id.trim()
        : name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') ||
          `label-${labels.length + 1}`
    while (seenIds.has(id)) id = `${id}-${labels.length + 1}`
    seenIds.add(id)

    labels.push({
      id,
      name,
      min_score: minScore,
      max_score: maxScore,
    })
  }

  if (labels.length === 0) {
    return DEFAULT_FIT_LABELS.map((item) => ({ ...item }))
  }

  const ordered = [...labels].sort(
    (a, b) => a.min_score - b.min_score || a.max_score - b.max_score,
  )
  for (let i = 0; i < ordered.length; i += 1) {
    for (let j = i + 1; j < ordered.length; j += 1) {
      if (
        rangesOverlap(
          ordered[i].min_score,
          ordered[i].max_score,
          ordered[j].min_score,
          ordered[j].max_score,
        )
      ) {
        return DEFAULT_FIT_LABELS.map((item) => ({ ...item }))
      }
    }
  }

  return labels
}

export function resolveFitBand(score, labels = DEFAULT_FIT_LABELS) {
  if (typeof score !== 'number') return null
  const bands = normalizeFitLabels(labels)
  return (
    bands.find((band) => score >= band.min_score && score <= band.max_score) ?? null
  )
}

export function topFitLabelId(labels = DEFAULT_FIT_LABELS) {
  const bands = normalizeFitLabels(labels)
  if (bands.length === 0) return null
  return [...bands].sort((a, b) => b.min_score - a.min_score)[0].id
}

function toneForBand(band, labels) {
  if (!band) return 'neutral'
  const bands = [...normalizeFitLabels(labels)].sort((a, b) => b.min_score - a.min_score)
  const index = bands.findIndex((item) => item.id === band.id)
  if (index <= 0) return 'success'
  if (index >= bands.length - 1) return 'danger'
  return 'warning'
}

export function isPendingApplicant(applicant) {
  return applicantScore(applicant) == null
}

export function applicantScore(applicant) {
  return normalizeMatchScore(applicant?.resume_score)
}

export function fitLabel(score, labels = DEFAULT_FIT_LABELS) {
  if (typeof score !== 'number') return 'Pending'
  return resolveFitBand(score, labels)?.name ?? 'Unrated'
}

export function fitTone(score, labels = DEFAULT_FIT_LABELS) {
  if (typeof score !== 'number') return 'neutral'
  return toneForBand(resolveFitBand(score, labels), labels)
}

export function fitBorderClass(score, labels = DEFAULT_FIT_LABELS) {
  const tone = fitTone(score, labels)
  if (tone === 'success') return 'border-l-emerald-500'
  if (tone === 'warning') return 'border-l-amber-500'
  if (tone === 'danger') return 'border-l-red-400'
  return 'border-l-outline-variant'
}

export function scoreTextClass(score, labels = DEFAULT_FIT_LABELS) {
  const tone = fitTone(score, labels)
  if (tone === 'success') return 'text-emerald-800'
  if (tone === 'warning') return 'text-amber-800'
  if (tone === 'danger') return 'text-red-700'
  return 'text-on-surface-variant'
}

export function matchesFitFilter(applicant, filter, labels = DEFAULT_FIT_LABELS) {
  const score = applicantScore(applicant)
  if (filter === 'all') return true
  if (filter === 'pending') return score == null
  if (filter === 'screened') return score != null
  if (score == null) return false
  const band = resolveFitBand(score, labels)
  return band?.id === filter
}

export function fitFilterOptions(labels = DEFAULT_FIT_LABELS) {
  const bands = [...normalizeFitLabels(labels)].sort((a, b) => b.min_score - a.min_score)
  return [
    { value: 'all', label: 'All fit levels' },
    ...bands.map((band) => ({
      value: band.id,
      label: `${band.name} (${formatScoreBound(band.min_score)}–${formatScoreBound(band.max_score)})`,
    })),
    { value: 'pending', label: 'Pending' },
    { value: 'screened', label: 'Scored' },
  ]
}

export function candidateName(applicant) {
  const name = [applicant?.first_name, applicant?.last_name].filter(Boolean).join(' ')
  return name || applicant?.email || 'Unknown'
}

export function candidateInitials(applicant) {
  const first = applicant?.first_name?.trim()?.[0] ?? ''
  const last = applicant?.last_name?.trim()?.[0] ?? ''
  const initials = `${first}${last}`.toUpperCase()
  if (initials) return initials
  const email = applicant?.email?.trim()?.[0]
  return email ? email.toUpperCase() : '?'
}

const STATUS_LABELS = {
  applied: 'Applied',
  interview_scheduled: 'Interview scheduled',
  interview_completed: 'Interview completed',
  shortlist_for_l1: 'Selected for L1',
  rejected_low_score: 'Rejected Low Score',
  rejected_screening: 'Rejected Screening',
}

/** Rejected before screening (low score) or after it (screening). */
export const REJECTED_STATUSES = Object.freeze(['rejected_low_score', 'rejected_screening'])

export function isRejectedStatus(status) {
  return REJECTED_STATUSES.includes(status)
}

/** Applicant list tabs, in pipeline order. */
export const APPLICANT_TABS = Object.freeze([
  { id: 'scored', label: 'Scored' },
  { id: 'interviews', label: 'Interview' },
  { id: 'l1', label: 'L1 selected' },
  { id: 'rejected', label: 'Rejected' },
])

/**
 * Which applicant list tab an application belongs in: not yet booked for a
 * screening (including still awaiting a score), booked / interviewed,
 * selected for the L1 interview, or rejected (before or after screening).
 */
export function applicantTab(applicant) {
  if (isRejectedStatus(applicant?.status)) return 'rejected'
  if (applicant?.status === 'shortlist_for_l1') return 'l1'
  if (applicant?.status === 'applied') return 'scored'
  return 'interviews'
}

function timelineEventTypes(timeline) {
  const types = new Set()
  for (const event of Array.isArray(timeline) ? timeline : []) {
    // HR reverted the rejection (technical failure): it no longer counts.
    if (event.event_type === 'rejection_reverted') types.delete('rejected')
    types.add(event.event_type)
  }
  return types
}

// Ended by a problem on our side while the candidate was still answering
// (ai-core RESCHEDULE_REASONS): HR reschedules instead of judging the result.
export const RESCHEDULE_END_REASONS = new Set(['speech_service_unavailable'])

export function endedByOurOutage(terminationReason) {
  return RESCHEDULE_END_REASONS.has(terminationReason)
}

/** Status shown while a screening cut short by our outage awaits a retake. */
export const OUTAGE_STATUS_LABEL = 'Screening failed · reschedule'

// The latest screening's own outcome, for lists that have no timeline (Bug-47).
const SCREENING_STATUS_LABELS = {
  no_show: 'Interview not attended',
  failed: 'Screening failed',
  cancelled: 'Screening cancelled',
  in_progress: 'Interview in progress',
}

export function formatApplicationStatus(status, source, timeline, screeningStatus, endReason) {
  if (!status) return '—'
  if (isRejectedStatus(status)) return STATUS_LABELS[status]
  if (status === 'shortlist_for_l1') return 'Selected for L1'
  // Our speech recognition stopped mid-interview: not a real result, so tell
  // HR it needs a retake instead of "Interview completed".
  if (
    ['interview_scheduled', 'interview_completed'].includes(status) &&
    (screeningStatus == null || screeningStatus === 'completed') &&
    endedByOurOutage(endReason)
  ) {
    return OUTAGE_STATUS_LABEL
  }
  if (status === 'interview_completed') return 'Interview completed'
  if (SCREENING_STATUS_LABELS[screeningStatus]) return SCREENING_STATUS_LABELS[screeningStatus]

  const types = timelineEventTypes(timeline)
  // Outcome of the latest booking first: "Invite sent" stayed after the
  // interview had run (no-show, failed, in progress).
  const attempt = screeningAttemptEventTypes(timeline)
  if (attempt.has('screening_no_show')) return 'Interview not attended'
  if (attempt.has('screening_failed')) return 'Screening failed'
  if (attempt.has('screening_cancelled')) return 'Screening cancelled'
  if (attempt.has('screening_in_progress')) return 'Interview in progress'
  if (types.has('invite_sent')) return 'Invite sent'
  if (status === 'interview_scheduled' || types.has('screening_scheduled')) {
    return 'Screening scheduled'
  }
  if (types.has('under_hr_review')) return 'HR review'
  if (status === 'applied' && (source === 'hr_bulk' || source === 'param')) return 'Scored'
  if (status === 'applied' && source === 'candidate') return 'Applied'
  return STATUS_LABELS[status] ?? status.replaceAll('_', ' ')
}

export function canScheduleScreening(detail, timeline) {
  if (!detail || detail.status !== 'applied') return false
  const types = timelineEventTypes(timeline)
  if (
    types.has('screening_scheduled') ||
    types.has('rejected') ||
    types.has('shortlisted_for_l1')
  ) {
    return false
  }
  if (!(types.has('job_fit') || Boolean(detail.job_fit_analysis))) return false
  return types.has('under_hr_review')
}

/**
 * Event types since the latest screening booking (scheduled or rescheduled).
 * A reschedule starts a fresh attempt, so an earlier failure or no-show must
 * not count against it.
 */
function screeningAttemptEventTypes(timeline) {
  const list = Array.isArray(timeline) ? timeline : []
  let start = -1
  list.forEach((event, index) => {
    if (
      event.event_type === 'screening_scheduled' ||
      event.event_type === 'screening_rescheduled'
    ) {
      start = index
    }
  })
  return new Set(start < 0 ? [] : list.slice(start).map((event) => event.event_type))
}

/**
 * Mirrors core-api's reschedule rule. Reschedule when the session hasn't
 * started, failed, was a no-show, or ran / is running with no answer scored
 * yet (candidate never joined, silence, left early).
 * @param {{ sessionStatus?: string|null, scoredAnswers?: number|null }} session
 *   scoredAnswers: answers scored in this attempt (null while unknown).
 */
export function canRescheduleScreening(
  detail,
  timeline,
  { sessionStatus = null, scoredAnswers = null, endReason = null } = {},
) {
  if (!detail || !sessionStatus) return false
  const types = timelineEventTypes(timeline)
  if (!types.has('screening_scheduled')) return false
  if (types.has('rejected') || types.has('shortlisted_for_l1')) return false
  if (!screeningSlotFromTimeline(timeline)?.sessionId) return false

  // A screening HR cancelled can be booked again.
  const notStartedOrRetry = ['scheduled', 'rescheduled', 'failed', 'no_show', 'cancelled'].includes(
    sessionStatus,
  )
  const ranWithoutAnswers =
    ['in_progress', 'completed'].includes(sessionStatus) && scoredAnswers === 0
  // Our speech recognition stopped hearing the candidate (e.g. the provider's
  // daily limit): retake it however many answers were scored.
  const cutShortByUs = sessionStatus === 'completed' && endedByOurOutage(endReason)
  if (!notStartedOrRetry && !ranWithoutAnswers && !cutShortByUs) return false

  // A finished attempt may have moved the application to interview_completed.
  return ['interview_scheduled', 'interview_completed'].includes(detail.status)
}

/** Mirrors core-api: HR can cancel a booked screening until it starts. */
export function canCancelScreening(detail, timeline, sessionStatus) {
  if (!detail || !['scheduled', 'rescheduled'].includes(sessionStatus)) return false
  const types = timelineEventTypes(timeline)
  if (types.has('rejected') || types.has('shortlisted_for_l1')) return false
  if (!screeningSlotFromTimeline(timeline)?.sessionId) return false
  return detail.status === 'interview_scheduled'
}

/**
 * Mirrors core-api: a completed screening can be marked as a technical
 * failure (speech recognition stopped, bot lost the candidate, ...) until the
 * candidate is selected for L1. A rejection on it is reverted.
 */
export function canMarkTechnicalFailure(detail, sessionStatus) {
  if (!detail || sessionStatus !== 'completed') return false
  return ['interview_scheduled', 'interview_completed', 'rejected_screening'].includes(
    detail.status,
  )
}

/** Screening is booked but has no outcome yet, so the bot can still change its status. */
export function isScreeningLive(timeline) {
  const types = timelineEventTypes(timeline)
  if (types.has('rejected') || types.has('shortlisted_for_l1')) return false
  const attempt = screeningAttemptEventTypes(timeline)
  if (attempt.size === 0) return false
  return !(
    attempt.has('screening_completed') ||
    attempt.has('screening_no_show') ||
    attempt.has('screening_cancelled') ||
    attempt.has('screening_failed')
  )
}

/** Latest scheduled/rescheduled slot from timeline metadata. */
export function screeningSlotFromTimeline(timeline, candidateEmail = null) {
  const list = Array.isArray(timeline) ? timeline : []
  let last = null
  for (const event of list) {
    if (
      event.event_type === 'screening_scheduled' ||
      event.event_type === 'screening_rescheduled'
    ) {
      last = event
    }
  }
  if (!last?.metadata || typeof last.metadata !== 'object') return null
  const meta = last.metadata
  const candidate = String(candidateEmail || '').trim().toLowerCase()
  const additional = Array.isArray(meta.additional_emails)
    ? meta.additional_emails.filter(
        (email) =>
          typeof email === 'string' &&
          email.trim() &&
          email.trim().toLowerCase() !== candidate,
      )
    : []
  return {
    sessionId:
      typeof meta.interview_session_id === 'string'
        ? meta.interview_session_id
        : null,
    scheduledAt:
      typeof meta.scheduled_at === 'string' ? meta.scheduled_at : null,
    durationMinutes:
      typeof meta.duration_minutes === 'number' ? meta.duration_minutes : 30,
    additionalEmails: additional,
  }
}

/** Session id for analysis/report — falls back to completed/in-progress events. */
export function interviewSessionIdFromTimeline(timeline, candidateEmail = null) {
  const fromSlot = screeningSlotFromTimeline(timeline, candidateEmail)?.sessionId
  if (fromSlot) return fromSlot

  const list = Array.isArray(timeline) ? timeline : []
  for (let i = list.length - 1; i >= 0; i -= 1) {
    const event = list[i]
    if (
      event?.event_type === 'screening_completed' ||
      event?.event_type === 'screening_in_progress' ||
      event?.event_type === 'analysis_ready'
    ) {
      const id = event?.metadata?.interview_session_id
      if (typeof id === 'string' && id) return id
    }
  }
  return null
}

export function canShowInterviewAnalysis(timeline, sessionStatus = null) {
  // A no-show still has its recording (and the "no answers" summary) to show.
  if (sessionStatus === 'completed' || sessionStatus === 'no_show') return true
  // Latest attempt only: after a reschedule the earlier attempt's
  // "completed" must not show its (cleared) analysis for the new one.
  const types = screeningAttemptEventTypes(timeline)
  return (
    types.has('screening_completed') ||
    types.has('screening_no_show') ||
    types.has('analysis_ready')
  )
}

/** The latest screening ended (attended or not), so HR can decide on it. */
function isScreeningFinished(timeline) {
  const attempt = screeningAttemptEventTypes(timeline)
  return (
    attempt.has('screening_completed') ||
    attempt.has('screening_no_show') ||
    attempt.has('screening_failed') ||
    attempt.has('screening_cancelled')
  )
}

/**
 * Mirrors core-api's reject rule: which rejection applies now, or null when
 * the applicant cannot be rejected (already decided, scoring not done, or a
 * screening still booked / under way).
 * @returns {'rejected_low_score'|'rejected_screening'|null}
 */
export function rejectionStatusFor(detail, timeline) {
  if (!detail) return null
  if (isRejectedStatus(detail.status) || detail.status === 'shortlist_for_l1') return null
  const types = timelineEventTypes(timeline)
  if (types.has('rejected') || types.has('shortlisted_for_l1')) return null
  if (detail.status === 'applied') {
    return types.has('job_fit') || Boolean(detail.job_fit_analysis) ? 'rejected_low_score' : null
  }
  if (detail.status === 'interview_completed') return 'rejected_screening'
  if (detail.status === 'interview_scheduled' && isScreeningFinished(timeline)) {
    // A cancelled screening never took place: the job analysis score decides.
    return screeningAttemptEventTypes(timeline).has('screening_cancelled')
      ? 'rejected_low_score'
      : 'rejected_screening'
  }
  return null
}

/**
 * HR can select the candidate for L1 once a screening they attended is over
 * (core-api refuses no-show / failed / cancelled screenings).
 */
export function canSelectForL1(detail, timeline) {
  if (rejectionStatusFor(detail, timeline) !== 'rejected_screening') return false
  if (detail.status === 'interview_completed') return true
  return screeningAttemptEventTypes(timeline).has('screening_completed')
}

/** Job fit can be recalculated only until a screening is scheduled. */
export function canRerunJobFit(detail, timeline) {
  if (!detail || detail.status !== 'applied') return false
  return !timelineEventTypes(timeline).has('screening_scheduled')
}

export function resolveMatchScore(detail) {
  const direct = normalizeMatchScore(detail?.resume_score)
  if (direct != null) return direct
  const analysis = detail?.job_fit_analysis
  if (analysis && typeof analysis === 'object') {
    return normalizeMatchScore(analysis.match_score)
  }
  return null
}

function formatOutOfTen(score) {
  const normalized = normalizeMatchScore(score)
  if (normalized == null) return '—'
  return `${normalized.toFixed(1)}/10`
}

function skillsScoreFromBreakdown(breakdown) {
  const skills = numericScore(breakdown.skills_score)
  if (skills != null) return skills

  // Legacy fit payloads used separate must-have / nice-to-have scores.
  const mustHave = numericScore(breakdown.must_have_skills_score)
  const goodToHave = numericScore(breakdown.good_to_have_skills_score)
  if (mustHave == null && goodToHave == null) return null
  return ((mustHave ?? 0) * 40 + (goodToHave ?? 0) * 20) / 60
}

/**
 * Score cards for the application detail header.
 * @param {object|null|undefined} analysis job_fit_analysis payload
 * @param {number|null|undefined} overallScore canonical score (prefer resume_score via resolveMatchScore)
 */
export function scoreBreakdownCards(analysis, overallScore = null) {
  if (!analysis || typeof analysis !== 'object') return []

  const overall =
    overallScore != null
      ? normalizeMatchScore(overallScore)
      : normalizeMatchScore(analysis.match_score)

  const breakdown = analysis.score_breakdown
  if (!breakdown || typeof breakdown !== 'object') {
    return overall == null
      ? []
      : [{ label: 'Overall', value: formatOutOfTen(overall) }]
  }

  // Prefer the persisted resume_score for Overall so it matches lists / AI match header.
  return [
    {
      label: 'Overall',
      value: formatOutOfTen(overall),
    },
    {
      label: 'Skills',
      value: formatOutOfTen(skillsScoreFromBreakdown(breakdown)),
    },
    {
      label: 'Experience',
      value: formatOutOfTen(numericScore(breakdown.experience_score)),
    },
    {
      label: 'Qualifications',
      value: formatOutOfTen(numericScore(breakdown.qualifications_score)),
    },
  ]
}

export function jobSubtitle(job) {
  if (!job) return ''
  return [
    job.location,
    formatWorkType(job.work_type),
    formatJobType(job.job_type),
    formatExperienceRange(job.experience_min, job.experience_max),
  ]
    .filter((part) => part && part !== '—')
    .join(' · ')
}

function formatJobType(value) {
  const labels = {
    full_time: 'Full-time',
    part_time: 'Part-time',
    contract: 'Contract',
  }
  return labels[value] || null
}

function formatWorkType(value) {
  const labels = {
    onsite: 'On-site',
    hybrid: 'Hybrid',
    remote: 'Remote',
  }
  return labels[value] || null
}

function formatExperienceRange(min, max) {
  const format = (value) => {
    if (value == null || value === '') return null
    const n = Number(value)
    if (!Number.isFinite(n)) return String(value)
    const normalized = Math.round(n * 10) / 10
    return Number.isInteger(normalized) ? String(normalized) : String(normalized)
  }
  const minLabel = format(min)
  const maxLabel = format(max)
  if (minLabel == null && maxLabel == null) return null
  if (minLabel != null && maxLabel != null) return `${minLabel}–${maxLabel} YOE`
  if (minLabel != null) return `${minLabel}+ YOE`
  return `Up to ${maxLabel} YOE`
}
