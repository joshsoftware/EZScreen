export const TIMELINE_LADDER = Object.freeze([
  {
    id: 'intake',
    eventTypes: ['scored', 'applied'],
    icon: 'how_to_reg',
    titleForSource(source) {
      return source === 'candidate' ? 'Applied' : 'Scored'
    },
    descriptionForSource(source) {
      if (source === 'candidate') return 'Candidate submitted this application'
      if (source === 'param') return 'Imported from Param'
      return 'Added from HR bulk screening'
    },
  },
  {
    id: 'resume_parsed',
    eventTypes: ['resume_parsed'],
    icon: 'description',
    title: 'Resume parsed',
    description: 'Structured resume data is ready',
  },
  {
    id: 'job_fit',
    eventTypes: ['job_fit'],
    icon: 'analytics',
    title: 'Job fit',
    description: 'Match score and analysis computed',
  },
  {
    id: 'under_hr_review',
    eventTypes: ['under_hr_review'],
    icon: 'rate_review',
    title: 'HR review',
    description: 'Automatically opened after job fit',
  },
  {
    id: 'screening_scheduled',
    eventTypes: ['screening_scheduled'],
    icon: 'event',
    title: 'Screening scheduled',
    description: 'AI screening slot is booked',
  },
  {
    id: 'invite_sent',
    eventTypes: ['invite_sent'],
    icon: 'mail',
    title: 'Invite sent',
    description: 'Candidate received the screening invite',
  },
  {
    id: 'screening_in_progress',
    eventTypes: ['screening_in_progress'],
    icon: 'videocam',
    title: 'Screening in progress',
    description: 'Candidate is in the AI interview',
  },
  {
    id: 'screening_completed',
    eventTypes: ['screening_completed'],
    icon: 'task_alt',
    title: 'Screening completed',
    description: 'Interview session finished',
  },
  {
    id: 'analysis_ready',
    eventTypes: ['analysis_ready'],
    icon: 'psychology',
    title: 'Analysis ready',
    description: 'Screening insights are available',
  },
  {
    id: 'decision',
    eventTypes: ['shortlisted_for_l1', 'rejected'],
    icon: 'flag',
    title: 'Decision',
    description: 'Select for L1 or reject after review',
  },
])

const BRANCH_LABELS = {
  screening_rescheduled: 'Rescheduled',
  screening_no_show: 'Interview not attended',
  screening_cancelled: 'Cancelled',
  screening_failed: 'Screening failed',
  l1_report_sent: 'Report sent to L1 panel',
  rejection_reverted: 'Rejection reverted',
}

function branchTitle(event) {
  const reason = typeof event.metadata?.reason === 'string' ? event.metadata.reason : ''
  if (event.event_type === 'screening_failed' && event.metadata?.technical_failure) {
    return reason ? `Screening failed · technical issue: ${reason}` : 'Screening failed · technical issue'
  }
  if (event.event_type === 'rejection_reverted' && reason) {
    return `Rejection reverted · ${reason}`
  }
  if (event.event_type === 'screening_cancelled') {
    const parts = ['Cancelled']
    if (reason) parts.push(reason)
    if (event.metadata?.candidate_notified === false) parts.push('candidate not emailed')
    return parts.join(' · ')
  }
  return BRANCH_LABELS[event.event_type]
}

/** Drop rejections HR later reverted (a technical failure, not the candidate). */
function withoutRevertedRejections(list) {
  const lastRevert = list.map((event) => event.event_type).lastIndexOf('rejection_reverted')
  if (lastRevert < 0) return list
  return list.filter((event, index) => !(event.event_type === 'rejected' && index < lastRevert))
}

// Once any of these follows the latest (re)schedule, that meeting is over and
// its Meet link must not be offered as joinable.
const MEETING_ENDED_EVENTS = new Set([
  'screening_completed',
  'analysis_ready',
  'screening_no_show',
  'screening_cancelled',
  'screening_failed',
  'shortlisted_for_l1',
  'rejected',
])

function meetingEndedAfter(allEvents, scheduleEvent) {
  const list = allEvents || []
  const from = list.indexOf(scheduleEvent)
  return list
    .slice(from + 1)
    .some((event) => MEETING_ENDED_EVENTS.has(event.event_type))
}

function eventsForStep(events, step) {
  const types = new Set(step.eventTypes)
  return events.filter((event) => types.has(event.event_type))
}

function lastMatching(matching) {
  return matching.length > 0 ? matching[matching.length - 1] : undefined
}

function stepTitle(step, source, matchingEvents) {
  const last = lastMatching(matchingEvents)
  if (step.id === 'intake') return step.titleForSource(source)
  if (step.id === 'decision' && last?.event_type === 'rejected') {
    if (last.to_status === 'rejected_screening') return 'Rejected Screening'
    if (last.to_status === 'rejected_low_score') return 'Rejected Low Score'
    return 'Rejected'
  }
  if (step.id === 'decision' && last?.event_type === 'shortlisted_for_l1') {
    return 'Selected for L1'
  }
  return step.title
}

function stepExtra(step, matchingEvents, allEvents) {
  let last = lastMatching(matchingEvents)
  if (step.id === 'screening_scheduled') {
    const rescheduled = (allEvents || []).filter(
      (event) => event.event_type === 'screening_rescheduled',
    )
    last = lastMatching([...matchingEvents, ...rescheduled])
  }
  if (!last?.metadata || typeof last.metadata !== 'object') return null
  if (step.id === 'screening_scheduled') {
    const meet = last.metadata.gmeet_link
    const attendees = Array.isArray(last.metadata.attendees)
      ? last.metadata.attendees.filter((email) => typeof email === 'string')
      : []
    const duration =
      typeof last.metadata.duration_minutes === 'number'
        ? last.metadata.duration_minutes
        : null
    const joinable =
      typeof meet === 'string' && meet && !meetingEndedAfter(allEvents, last)
    return {
      gmeetLink: joinable ? meet : null,
      attendees,
      scheduledAt:
        typeof last.metadata.scheduled_at === 'string'
          ? last.metadata.scheduled_at
          : null,
      durationMinutes: duration,
    }
  }
  if (step.id === 'invite_sent') {
    const recipients = Array.isArray(last.metadata.recipients)
      ? last.metadata.recipients.filter((email) => typeof email === 'string')
      : []
    return {
      attendees: recipients,
    }
  }
  return null
}

export function buildTimelineSteps(events, source) {
  const all = Array.isArray(events) ? events : []
  const list = withoutRevertedRejections(all)
  const rejectedAt = list.findIndex((event) => event.event_type === 'rejected')
  const terminal = rejectedAt >= 0 || list.some((e) => e.event_type === 'shortlisted_for_l1')

  let foundCurrent = false
  const steps = TIMELINE_LADDER.map((step) => {
    const matching = eventsForStep(list, step)
    const done = matching.length > 0
    const last = lastMatching(matching)
    let state = 'upcoming'
    if (done) {
      state = last?.event_type === 'rejected' ? 'rejected' : 'done'
    } else if (terminal) {
      state = 'skipped'
    } else if (!foundCurrent) {
      state = 'current'
      foundCurrent = true
    }

    const extra = stepExtra(step, matching, list)

    return {
      id: step.id,
      icon: step.icon,
      title: stepTitle(step, source, matching),
      description:
        step.id === 'intake' ? step.descriptionForSource(source) : step.description,
      state,
      at: last?.created_at ?? null,
      extraCount: Math.max(matching.length - 1, 0),
      rerun: Boolean(last?.metadata?.rerun),
      gmeetLink: extra?.gmeetLink ?? null,
      attendees: extra?.attendees ?? [],
      scheduledAt: extra?.scheduledAt ?? null,
      durationMinutes: extra?.durationMinutes ?? null,
      actionId: step.id,
    }
  })

  const branches = all
    .filter((event) => BRANCH_LABELS[event.event_type])
    .map((event) => ({
      id: event.id,
      title: branchTitle(event),
      at: event.created_at,
    }))

  return { steps, branches }
}
