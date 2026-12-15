import { useState } from 'react'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Panel } from '../../components/ui/PageHeader'
import { Skeleton } from '../../components/ui/Skeleton'
import { cn } from '../../lib/cn'
import { formatDateTime } from './jobFields'
import { ReEvaluateScreeningModal } from './ReEvaluateScreeningModal'
import {
  FEEDBACK_RATINGS,
  OVERALL_RATING_KEY,
  RATING_WORDS,
} from '../candidate/feedbackQuestions'

function asNumber(value) {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

export function interviewScoreTone(score) {
  if (score == null) return 'neutral'
  if (score >= 7) return 'success'
  if (score >= 5) return 'warning'
  return 'danger'
}

// Fewer scored answers than this can't judge fit: shown as "Incomplete"
// instead of a score. Same rule as ai-core and core-api
// (screening_completeness.py).
export const MIN_ANSWERS_FOR_VERDICT = 4

export function isIncompleteScreening(evaluatedCount) {
  if (evaluatedCount == null) return false
  return evaluatedCount < MIN_ANSWERS_FOR_VERDICT
}

// Why the interview ended, for HR. A normal finish has no badge.
const END_REASON_BADGES = {
  candidate_silence: { label: 'Ended early · candidate stopped responding', tone: 'warning' },
  candidate_left: { label: 'Ended early · candidate left the meeting', tone: 'warning' },
  candidate_absent: { label: "Candidate didn't join or never spoke", tone: 'warning' },
  meeting_ended: { label: 'Ended early · meeting was ended', tone: 'warning' },
  transport_disconnected: { label: 'Ended early · bot lost its connection', tone: 'warning' },
  time_limit: { label: 'Ended at the booked time', tone: 'neutral' },
  rescheduled: { label: 'Ended · rescheduled', tone: 'neutral' },
  tts_unavailable: { label: 'Ended early · technical problem on our side', tone: 'danger' },
  pipeline_failed: { label: 'Ended early · technical problem on our side', tone: 'danger' },
  speech_service_unavailable: {
    label: "Ended early · speech recognition stopped (our side)",
    tone: 'danger',
  },
}

// Ended by a problem on our side while the candidate was still answering
// (ai-core RESCHEDULE_REASONS): HR reschedules instead of judging the result.
export const RESCHEDULE_END_REASONS = new Set(['speech_service_unavailable'])

export function endedByOurOutage(terminationReason) {
  return RESCHEDULE_END_REASONS.has(terminationReason)
}

export function endReasonBadge(terminationReason) {
  return END_REASON_BADGES[terminationReason] ?? null
}

export function interviewDecisionLabel(score, evaluatedCount = null) {
  if (score == null) return 'Awaiting score'
  // Nothing was assessed (silent / left / skipped everything): a 0 isn't a verdict.
  if (evaluatedCount === 0) return 'No answers scored'
  if (isIncompleteScreening(evaluatedCount)) return 'Incomplete'
  if (score >= 7) return 'Strong fit'
  if (score >= 5) return 'Borderline'
  return 'Not a strong fit'
}

/** Pull overall score + decision label from a GET /analysis payload. */
export function interviewAnalysisHeader(analysis) {
  const summary =
    analysis?.analysis_result?.final_summary &&
    typeof analysis.analysis_result.final_summary === 'object'
      ? analysis.analysis_result.final_summary
      : null
  const overall = asNumber(summary?.overall_score)
  if (overall == null && !summary) return null
  const evaluations = analysis?.analysis_result?.evaluations
  const evaluatedCount = Array.isArray(evaluations) ? evaluations.length : null
  const incomplete = isIncompleteScreening(evaluatedCount)
  return {
    // Too few answers: no score, just "Incomplete".
    overall: incomplete ? null : overall,
    label: interviewDecisionLabel(overall, evaluatedCount),
    tone: incomplete ? 'neutral' : interviewScoreTone(overall),
  }
}

// Same weights as the screening summary. An unasked category gives its
// weight to Must-have, matching calculate_final_weighted_score.
const SCREENING_CATEGORIES = [
  { key: 'must_have_matched', label: 'Must-have', field: 'raw_must_have_score', weight: 60 },
  { key: 'experience_domain', label: 'Domain', field: 'raw_domain_expertise_score', weight: 20 },
  { key: 'good_to_have', label: 'Good to have', field: 'raw_good_to_have_score', weight: 10 },
  { key: 'lacking_skill', label: 'Skill gaps', field: 'raw_lacking_skill_score', weight: 10 },
]

function formatShare(percent) {
  if (percent == null || !Number.isFinite(percent)) return '—'
  const rounded = Math.round(percent * 10) / 10
  return Number.isInteger(rounded) ? `${rounded}%` : `${rounded.toFixed(1)}%`
}

function screeningCategoryBreakdown(summary, evaluations) {
  const counts = Object.fromEntries(SCREENING_CATEGORIES.map((item) => [item.key, 0]))
  for (const evaluation of evaluations) {
    const key = evaluation?.category
    if (key in counts) counts[key] += 1
  }
  const knowsWhatWasAsked = Object.values(counts).some((count) => count > 0)

  const weights = Object.fromEntries(SCREENING_CATEGORIES.map((item) => [item.key, item.weight]))
  if (knowsWhatWasAsked) {
    for (const item of SCREENING_CATEGORIES) {
      if (item.key === 'must_have_matched' || counts[item.key] > 0) continue
      weights.must_have_matched += weights[item.key]
      weights[item.key] = 0
    }
  }

  return SCREENING_CATEGORIES.flatMap((item) => {
    const value = asNumber(summary?.[item.field])
    const weight = weights[item.key]
    const asked = knowsWhatWasAsked ? counts[item.key] > 0 : weight > 0 && value != null
    if (value == null && !asked) return []
    const percent = weight > 0 && value != null ? (value / weight) * 100 : null
    return [{ label: item.label, value, weight, percent, asked }]
  })
}

function categoryLabel(category) {
  const map = {
    must_have_matched: 'Must-have',
    good_to_have: 'Good to have',
    experience_domain: 'Role & domain',
    lacking_skill: 'Skill gap',
  }
  return map[category] || String(category || 'Question').replaceAll('_', ' ')
}

function decisionBadgeLabel(decision) {
  if (!decision) return null
  return String(decision).replaceAll('_', ' ')
}

function recommendationLines(text) {
  if (!text || typeof text !== 'string') return []
  const trimmed = text.trim()
  if (!trimmed) return []
  const lines = trimmed
    .split('\n')
    .map((line) => line.replace(/^[•\-\*\s]+/, '').trim())
    .filter(Boolean)
  return lines.length > 0 ? lines : [trimmed]
}

function summaryRecommendationText(summary) {
  if (!summary || typeof summary !== 'object') return ''
  const primary = summary.final_recommendation
  if (typeof primary === 'string' && primary.trim()) return primary
  const fallback = summary.recommendation
  if (typeof fallback === 'string' && fallback.trim()) return fallback
  return ''
}

function FinalSummarySection({ summary, overall, lines, evaluated = null, incomplete = false }) {
  if (!summary && lines.length === 0) return null

  return (
    <section className="rounded-xl border border-outline-variant/70 bg-surface-container-lowest/60 p-md space-y-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-sm">
        <p className="font-label-md text-label-md text-on-surface tracking-wide">
          Final summary
        </p>
        {incomplete ? (
          <p className="text-body-sm text-on-surface-variant">
            Overall · <span className="font-medium text-on-surface">Incomplete</span>
          </p>
        ) : overall != null ? (
          <p className="text-body-sm text-on-surface-variant">
            Overall ·{' '}
            <span className="font-medium text-on-surface tabular-nums">
              {overall.toFixed(1)} / 10
            </span>
            <span className="mx-xs">·</span>
            {interviewDecisionLabel(overall, evaluated)}
          </p>
        ) : null}
      </div>

      {lines.length === 1 ? (
        <p className="text-body-sm text-on-surface leading-relaxed whitespace-pre-wrap">
          {lines[0]}
        </p>
      ) : lines.length > 1 ? (
        <ul className="text-body-sm text-on-surface space-y-xs list-disc pl-md">
          {lines.map((point) => (
            <li key={point.slice(0, 80)} className="leading-relaxed">
              {point}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-body-sm text-on-surface-variant italic">
          No written recommendation in the final summary.
        </p>
      )}
    </section>
  )
}

function KeywordInline({ found = [], missing = [] }) {
  const hasFound = found.length > 0
  const hasMissing = missing.length > 0
  if (!hasFound && !hasMissing) return null

  return (
    <p className="text-label-md text-on-surface-variant leading-relaxed">
      {hasFound ? (
        <>
          <span className="text-on-success-container font-medium">Covered</span>
          {': '}
          {found.join(', ')}
        </>
      ) : null}
      {hasFound && hasMissing ? <span className="mx-xs text-outline-variant">·</span> : null}
      {hasMissing ? (
        <>
          <span className="text-on-error-container font-medium">Missing</span>
          {': '}
          {missing.join(', ')}
        </>
      ) : null}
    </p>
  )
}

function SectionToggle({ title, count, defaultOpen = false, children }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="border-t border-outline-variant/70 pt-md">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center justify-between gap-sm text-left"
        aria-expanded={open}
      >
        <span className="font-label-md text-label-md text-on-surface tracking-wide">
          {title}
          {count != null ? (
            <span className="text-on-surface-variant font-normal"> · {count}</span>
          ) : null}
        </span>
        <span
          className="material-symbols-outlined text-[20px] text-on-surface-variant"
          aria-hidden
        >
          {open ? 'expand_less' : 'expand_more'}
        </span>
      </button>
      {open ? <div className="mt-sm space-y-sm">{children}</div> : null}
    </div>
  )
}

function EvaluationRow({ evaluation, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen)
  const score = asNumber(evaluation?.score)
  const followUps = Array.isArray(evaluation?.follow_ups) ? evaluation.follow_ups : []
  const bestFollowUp = followUps.reduce((best, item) => {
    const next = asNumber(item?.score)
    if (next == null) return best
    if (best == null || next > best) return next
    return best
  }, null)
  const tone = interviewScoreTone(score)

  return (
    <div className="border-b border-outline-variant/60 last:border-b-0">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-start gap-md py-md text-left hover:bg-surface-container-low/40 -mx-xs px-xs rounded-lg"
        aria-expanded={open}
      >
        <div
          className={cn(
            'shrink-0 w-12 text-center rounded-lg py-xs tabular-nums',
            tone === 'success'
              ? 'bg-success-container/40 text-on-success-container'
              : tone === 'warning'
                ? 'bg-warning-container/40 text-on-warning-container'
                : tone === 'danger'
                  ? 'bg-error-container/40 text-on-error-container'
                  : 'bg-surface-container-high text-on-surface-variant',
          )}
        >
          <p className="font-headline-sm text-headline-sm leading-none">
            {score != null ? score.toFixed(1) : '—'}
          </p>
          <p className="text-[10px] uppercase tracking-wide mt-xs opacity-80">/10</p>
        </div>
        <div className="min-w-0 flex-1 space-y-xs">
          <div className="flex flex-wrap items-center gap-xs">
            <Badge tone="info">{categoryLabel(evaluation?.category)}</Badge>
            {evaluation?.decision ? (
              <span className="text-label-md text-on-surface-variant">
                {decisionBadgeLabel(evaluation.decision)}
              </span>
            ) : null}
            {bestFollowUp != null && bestFollowUp !== score ? (
              <span className="text-label-md text-on-surface-variant">
                Follow-up · {bestFollowUp.toFixed(1)}
              </span>
            ) : null}
          </div>
          <p className="text-body-sm font-medium text-on-surface leading-snug line-clamp-2">
            {evaluation?.question}
          </p>
          {!open && evaluation?.candidate_answer ? (
            <p className="text-body-sm text-on-surface-variant line-clamp-1">
              {evaluation.candidate_answer}
            </p>
          ) : null}
        </div>
        <span
          className="material-symbols-outlined text-[20px] text-on-surface-variant shrink-0 mt-xs"
          aria-hidden
        >
          {open ? 'expand_less' : 'expand_more'}
        </span>
      </button>

      {open ? (
        <div className="pb-md pl-[3.75rem] space-y-sm">
          {evaluation?.candidate_answer ? (
            <div>
              <p className="font-label-md text-label-md text-on-surface-variant mb-xs">Answer</p>
              <p className="text-body-sm text-on-surface whitespace-pre-wrap leading-relaxed">
                {evaluation.candidate_answer}
              </p>
            </div>
          ) : null}
          {evaluation?.feedback ? (
            <p className="text-body-sm text-on-surface-variant leading-relaxed">
              {evaluation.feedback}
            </p>
          ) : null}
          <KeywordInline
            found={evaluation?.keywords_found}
            missing={evaluation?.keywords_missing}
          />

          {followUps.map((followUp, index) => {
            const fuScore = asNumber(followUp?.score)
            return (
              <div
                key={`${evaluation?.question_id}-fu-${index}`}
                className="border-l-2 border-outline-variant pl-md space-y-xs"
              >
                <div className="flex flex-wrap items-center gap-xs">
                  <span className="font-label-md text-label-md text-on-surface">
                    Follow-up {index + 1}
                  </span>
                  {fuScore != null ? (
                    <Badge tone={interviewScoreTone(fuScore)}>{fuScore.toFixed(1)}</Badge>
                  ) : null}
                </div>
                {followUp?.follow_up_question ? (
                  <p className="text-body-sm text-on-surface leading-snug">
                    {followUp.follow_up_question}
                  </p>
                ) : null}
                {followUp?.follow_up_answer ? (
                  <p className="text-body-sm text-on-surface-variant whitespace-pre-wrap">
                    {followUp.follow_up_answer}
                  </p>
                ) : null}
                {followUp?.feedback ? (
                  <p className="text-body-sm text-on-surface-variant leading-relaxed">
                    {followUp.feedback}
                  </p>
                ) : null}
                <KeywordInline
                  found={followUp?.keywords_found}
                  missing={followUp?.keywords_missing}
                />
              </div>
            )
          })}
        </div>
      ) : null}
    </div>
  )
}

function ChatBubble({ side, children, muted = false }) {
  const isBot = side === 'left'
  return (
    <div className={cn('flex w-full', isBot ? 'justify-start' : 'justify-end')}>
      <div
        className={cn(
          'max-w-[85%] sm:max-w-[75%] rounded-2xl px-md py-sm text-body-sm leading-relaxed whitespace-pre-wrap',
          isBot
            ? 'rounded-bl-md bg-surface-container-high text-on-surface'
            : muted
              ? 'rounded-br-md bg-primary-container/40 text-on-surface-variant italic'
              : 'rounded-br-md bg-primary-container text-on-primary-container',
        )}
      >
        {children}
      </div>
    </div>
  )
}

export function TranscriptTurn({ turn }) {
  const type = turn?.interaction_type || 'turn'
  const followUps = Array.isArray(turn?.follow_ups) ? turn.follow_ups : []
  const typeLabel = String(type).replaceAll('_', ' ')
  const showEmptyCandidate =
    !turn?.candidate_answer &&
    (type === 'silence_prompt' || type === 'closing' || type === 'question')

  return (
    <div className="space-y-sm py-md border-b border-outline-variant/40 last:border-b-0">
      <div className="flex flex-wrap items-center gap-xs px-xs">
        <span className="text-label-md text-on-surface-variant capitalize">{typeLabel}</span>
      </div>

      {turn?.bot_speech ? <ChatBubble side="left">{turn.bot_speech}</ChatBubble> : null}

      {turn?.candidate_answer ? (
        <ChatBubble side="right">{turn.candidate_answer}</ChatBubble>
      ) : showEmptyCandidate ? (
        <ChatBubble side="right" muted>
          No answer
        </ChatBubble>
      ) : null}

      {followUps.map((fu, index) => (
        <div key={`t-fu-${index}`} className="space-y-sm">
          {fu?.bot_speech ? <ChatBubble side="left">{fu.bot_speech}</ChatBubble> : null}
          {fu?.candidate_answer ? (
            <ChatBubble side="right">{fu.candidate_answer}</ChatBubble>
          ) : fu?.bot_speech ? (
            <ChatBubble side="right" muted>
              No answer
            </ChatBubble>
          ) : null}
        </div>
      ))}
    </div>
  )
}

function feedbackTone(value) {
  if (value >= 4) return { bar: 'bg-success', text: 'text-success', soft: 'bg-success-container/40 border-success-container' }
  if (value === 3) return { bar: 'bg-warning', text: 'text-warning', soft: 'bg-warning-container/50 border-warning-container' }
  return { bar: 'bg-error', text: 'text-error', soft: 'bg-error-container/40 border-error-container' }
}

function RatingStars({ value, className }) {
  return (
    <span className={cn('inline-flex', className)} aria-label={`${value} out of 5`}>
      {[1, 2, 3, 4, 5].map((n) => (
        <span
          key={n}
          aria-hidden
          className={cn(
            'material-symbols-outlined text-[18px] leading-none',
            n <= value ? 'text-[#f5a524]' : 'text-outline-variant',
          )}
          style={{ fontVariationSettings: `'FILL' ${n <= value ? 1 : 0}` }}
        >
          star
        </span>
      ))}
    </span>
  )
}

function RatingBar({ label, value }) {
  const tone = feedbackTone(value)
  return (
    <div className="space-y-xs">
      <div className="flex items-baseline justify-between gap-sm">
        <span className="text-body-sm text-on-surface">{label}</span>
        <span className={cn('text-label-md font-medium tabular-nums shrink-0', tone.text)}>
          {value}/5 · {RATING_WORDS[value - 1]}
        </span>
      </div>
      <div className="grid grid-cols-5 gap-[3px]" aria-hidden>
        {[1, 2, 3, 4, 5].map((n) => (
          <span
            key={n}
            className={cn(
              'h-1.5 rounded-full',
              n <= value ? tone.bar : 'bg-surface-container-high',
            )}
          />
        ))}
      </div>
    </div>
  )
}

function CandidateFeedbackSection({ feedback }) {
  if (!feedback) return null
  const overallItem = FEEDBACK_RATINGS.find((item) => item.key === OVERALL_RATING_KEY)
  const detailItems = FEEDBACK_RATINGS.filter((item) => item !== overallItem)
  const overall = feedback[overallItem.key]
  const details = detailItems.filter((item) => feedback[item.key] != null)
  const notes = [
    { label: 'Technical difficulties', icon: 'report', text: feedback.difficulties },
    { label: 'Suggestions and comments', icon: 'chat_bubble', text: feedback.comments },
  ].filter((note) => note.text)
  const overallTone = feedbackTone(overall)

  return (
    <section className="rounded-xl border border-outline-variant/70 bg-surface-container-lowest overflow-hidden">
      <header className="flex flex-wrap items-center justify-between gap-sm px-md py-sm border-b border-outline-variant/50 bg-surface-container-low/60">
        <div className="flex items-center gap-sm min-w-0">
          <span className="grid place-items-center h-8 w-8 rounded-lg bg-primary-container text-on-primary-container shrink-0">
            <span className="material-symbols-outlined text-[18px]" aria-hidden>
              rate_review
            </span>
          </span>
          <div className="min-w-0">
            <p className="font-label-md text-label-md text-on-surface tracking-wide">
              Candidate feedback
            </p>
            <p className="text-label-md text-on-surface-variant">
              How the candidate rated this screening
            </p>
          </div>
        </div>
        <p className="text-label-md text-on-surface-variant">
          Submitted {formatDateTime(feedback.submitted_at)}
        </p>
      </header>

      <div className="p-md grid gap-md md:grid-cols-[220px_minmax(0,1fr)]">
        <div
          className={cn(
            'rounded-xl border p-md flex flex-col items-center justify-center text-center gap-xs',
            overallTone.soft,
          )}
        >
          <p className="text-label-md text-on-surface-variant">{overallItem.label}</p>
          <p className="font-headline-md text-headline-md text-on-surface tabular-nums leading-none">
            {overall}
            <span className="text-body-sm text-on-surface-variant font-normal"> / 5</span>
          </p>
          <RatingStars value={overall} />
          <p className={cn('text-body-sm font-medium', overallTone.text)}>
            {RATING_WORDS[overall - 1]}
          </p>
        </div>

        {details.length > 0 ? (
          <div className="flex flex-col justify-center gap-md">
            {details.map((item) => (
              <RatingBar key={item.key} label={item.label} value={feedback[item.key]} />
            ))}
          </div>
        ) : (
          <p className="self-center text-body-sm text-on-surface-variant">
            The candidate only gave an overall rating.
          </p>
        )}
      </div>

      {notes.length > 0 ? (
        <div className="px-md pb-md grid gap-sm md:grid-cols-2">
          {notes.map((note) => (
            <div
              key={note.label}
              className="rounded-lg bg-surface-container-low/70 border-l-4 border-primary/60 px-md py-sm"
            >
              <p className="flex items-center gap-xs text-label-md text-on-surface-variant">
                <span className="material-symbols-outlined text-[16px]" aria-hidden>
                  {note.icon}
                </span>
                {note.label}
              </p>
              <p className="mt-xs text-body-sm text-on-surface whitespace-pre-wrap [overflow-wrap:anywhere]">
                “{note.text}”
              </p>
            </div>
          ))}
        </div>
      ) : null}
    </section>
  )
}

function Scorecard({
  overall,
  tone,
  breakdown,
  planned,
  evaluated,
  endBadge,
  incomplete,
  sessionStatus,
  summary,
  recordingUrl,
  recordingNote,
  ourOutage = false,
  onReschedule = null,
}) {
  const toneBox = incomplete
    ? 'border-outline-variant bg-surface-container-low'
    : tone === 'success'
      ? 'border-success-container/50 bg-success-container/15'
      : tone === 'warning'
        ? 'border-warning-container/50 bg-warning-container/15'
        : 'border-error-container/50 bg-error-container/15'

  return (
    <aside className={cn('rounded-xl border p-md space-y-md', toneBox)}>
      <div>
        <p className="font-label-md text-label-md text-on-surface-variant tracking-wide">
          Screening score
        </p>
        {incomplete ? (
          <>
            <p className="font-headline-md text-headline-md text-on-surface leading-none mt-xs">
              Incomplete
            </p>
            {ourOutage ? (
              <p className="text-body-sm text-on-surface-variant mt-sm">
                Only {evaluated} of {planned || 'the'} questions{' '}
                {evaluated === 1 ? 'was' : 'were'} answered before our speech recognition
                stopped working, so the bot could not hear the candidate. This was a technical
                problem on our side, not the candidate&apos;s. Reschedule the screening.
              </p>
            ) : (
              <p className="text-body-sm text-on-surface-variant mt-sm">
                Only {evaluated} of {planned || 'the'} questions{' '}
                {evaluated === 1 ? 'was' : 'were'} answered. At least {MIN_ANSWERS_FOR_VERDICT}{' '}
                are needed to judge fit, so no screening score is given. Consider rescheduling.
              </p>
            )}
          </>
        ) : (
          <>
            <p className="font-headline-md text-headline-md text-on-surface tabular-nums leading-none mt-xs">
              {overall != null ? overall.toFixed(1) : '—'}
              <span className="text-body-sm text-on-surface-variant font-normal"> / 10</span>
            </p>
            <p className="text-body-sm font-medium text-on-surface mt-sm">
              {interviewDecisionLabel(overall, evaluated)}
            </p>
            {ourOutage ? (
              <p className="text-body-sm text-on-surface-variant mt-sm">
                Our speech recognition stopped working before the end, so the remaining
                questions were not asked. This score covers only the answered questions; you
                can reschedule for a complete screening.
              </p>
            ) : null}
          </>
        )}
        {ourOutage && onReschedule ? (
          <Button size="sm" icon="event_repeat" className="mt-sm" onClick={onReschedule}>
            Reschedule screening
          </Button>
        ) : null}
      </div>

      <div className="flex flex-wrap gap-xs">
        {sessionStatus ? (
          <Badge tone="neutral">{String(sessionStatus).replaceAll('_', ' ')}</Badge>
        ) : null}
        {planned > 0 ? (
          <Badge tone="neutral">
            {evaluated}/{planned} evaluated
          </Badge>
        ) : null}
        {endBadge ? <Badge tone={endBadge.tone}>{endBadge.label}</Badge> : null}
      </div>

      {summary?.total_score != null && summary?.max_possible_score != null ? (
        <p className="text-label-md text-on-surface-variant">
          Raw score · {asNumber(summary.total_score) ?? '—'} /{' '}
          {asNumber(summary.max_possible_score) ?? '—'}
        </p>
      ) : null}

      {breakdown.length > 0 ? (
        <div className="space-y-sm">
          <p className="font-label-md text-label-md text-on-surface-variant tracking-wide">
            Category totals
          </p>
          {breakdown.map((item) => {
            const hasPoints = item.asked && item.weight > 0 && item.value != null
            const tone = hasPoints ? interviewScoreTone(item.percent / 10) : 'neutral'
            const scoreChip =
              tone === 'success'
                ? 'bg-success-container text-on-success-container'
                : tone === 'warning'
                  ? 'bg-warning-container text-on-warning-container'
                  : tone === 'danger'
                    ? 'bg-error-container text-on-error-container'
                    : 'bg-surface-container-high text-on-surface-variant'
            return (
              <div key={item.label} className="flex items-start justify-between gap-sm">
                <div className="min-w-0">
                  <p className="text-body-sm text-on-surface">{item.label}</p>
                  <p className="text-label-md tabular-nums text-on-surface-variant">
                    {hasPoints
                      ? `Weight ${item.weight} · ${item.value.toFixed(1)} pts`
                      : 'Not asked'}
                  </p>
                </div>
                {hasPoints ? (
                  <span
                    className={cn(
                      'shrink-0 rounded-md px-xs py-xs text-label-md font-medium tabular-nums',
                      scoreChip,
                    )}
                  >
                    {formatShare(item.percent)}
                  </span>
                ) : null}
              </div>
            )
          })}
        </div>
      ) : null}

      {recordingUrl ? (
        <div className="flex flex-col gap-xs pt-xs border-t border-outline-variant/50">
          <p className="font-label-md text-label-md text-on-surface-variant tracking-wide">
            Session recording
          </p>
          <video
            controls
            preload="metadata"
            src={recordingUrl}
            className="w-full rounded-lg bg-black"
          >
            Your browser cannot play this recording.
          </video>
          <a
            href={recordingUrl}
            target="_blank"
            rel="noreferrer"
            className="text-label-md text-primary hover:underline"
          >
            Open recording in a new tab
          </a>
        </div>
      ) : recordingNote ? (
        // Say why there's no recording instead of hiding the section (Bug-49).
        <div className="flex flex-col gap-xs pt-xs border-t border-outline-variant/50">
          <p className="font-label-md text-label-md text-on-surface-variant tracking-wide">
            Session recording
          </p>
          <p className="flex items-start gap-xs text-body-sm text-on-surface-variant">
            <span className="material-symbols-outlined text-[18px]" aria-hidden>
              videocam_off
            </span>
            {recordingNote}
          </p>
        </div>
      ) : null}
    </aside>
  )
}

function scoreText(value) {
  const n = asNumber(value)
  return n == null ? '—' : `${n.toFixed(1)}/10`
}

/**
 * Every scoring of this screening, oldest first: the bot's original result,
 * then each HR re-evaluation with who, when, and the score it produced.
 */
function EvaluationHistory({ reEvaluations }) {
  const rows = [
    {
      key: 'original',
      label: 'Original screening',
      detail: 'Scored by the AI interviewer',
      score: reEvaluations[0]?.previous_overall_score,
    },
    ...reEvaluations.map((run, index) => {
      const edited = Array.isArray(run.edited_question_ids) ? run.edited_question_ids : []
      return {
        key: `${run.at}-${index}`,
        label: `Re-evaluation ${index + 1}`,
        detail: [
          `by ${run.by_name || 'HR'} on ${formatDateTime(run.at)}`,
          `before: ${scoreText(run.previous_overall_score)}`,
          edited.length ? `corrected Q${edited.join(', Q')}` : 'no answers corrected',
        ].join(' · '),
        score: run.overall_score,
      }
    }),
  ]

  return (
    <SectionToggle title="Evaluation history" count={rows.length} defaultOpen>
      <ol className="rounded-xl border border-outline-variant/70 divide-y divide-outline-variant/50">
        {rows.map((row, index) => (
          <li key={row.key} className="flex flex-wrap items-baseline justify-between gap-xs px-md py-sm">
            <div className="min-w-0">
              <p className="text-body-sm font-medium text-on-surface">
                {row.label}
                {index === rows.length - 1 ? (
                  <span className="ml-xs text-label-md font-normal text-primary">· current</span>
                ) : null}
              </p>
              <p className="text-label-md text-on-surface-variant">{row.detail}</p>
            </div>
            <span className="text-body-sm font-medium text-on-surface tabular-nums">
              {scoreText(row.score)}
            </span>
          </li>
        ))}
      </ol>
    </SectionToggle>
  )
}

/**
 * Post-screening AI analysis report for org-admin applicant detail.
 * Layout: sticky scorecard (left) + evidence (right) on lg+.
 */
export function InterviewAnalysisPanel({
  analysis,
  loading = false,
  error = null,
  visible = false,
  attemptNumber = 1,
  sessionId = null,
  onReEvaluated,
  onReschedule = null,
}) {
  const [showReEvaluate, setShowReEvaluate] = useState(false)
  if (!visible && !loading) return null
  // After a reschedule, name the attempt so it lines up with "Earlier screenings".
  const panelTitle =
    attemptNumber > 1 ? `Screening ${attemptNumber} · Analysis` : 'Screening analysis'

  if (loading) {
    return (
      <Panel title={panelTitle}>
        <div className="grid lg:grid-cols-[minmax(240px,280px)_minmax(0,1fr)] gap-md">
          <Skeleton className="h-56 rounded-xl" />
          <Skeleton className="h-56 rounded-xl" />
        </div>
      </Panel>
    )
  }

  if (error) {
    return (
      <Panel title={panelTitle}>
        <Alert>{error}</Alert>
      </Panel>
    )
  }

  if (!analysis) {
    return (
      <Panel title={panelTitle}>
        <p className="text-body-sm text-on-surface-variant rounded-xl border border-dashed border-outline-variant px-md py-lg text-center">
          Analysis is not available yet for this screening session.
        </p>
      </Panel>
    )
  }

  const summary =
    analysis.analysis_result?.final_summary &&
    typeof analysis.analysis_result.final_summary === 'object'
      ? analysis.analysis_result.final_summary
      : null
  const overall = asNumber(summary?.overall_score)
  const evaluations = Array.isArray(analysis.analysis_result?.evaluations)
    ? analysis.analysis_result.evaluations
    : []
  const transcript = Array.isArray(analysis.conversation_transcript)
    ? analysis.conversation_transcript
    : []
  const lines = recommendationLines(summaryRecommendationText(summary))
  const planned = Number(analysis.questions_planned) || 0
  const evaluated = evaluations.length
  const terminationReason = summary?.termination_reason ?? null
  const incomplete = evaluated > 0 && isIncompleteScreening(evaluated)
  // Older analyses didn't store why they ended; a silence prompt was the only hint.
  const endBadge = terminationReason
    ? endReasonBadge(terminationReason)
    : transcript.some((t) => t?.interaction_type === 'silence_prompt')
      ? END_REASON_BADGES.candidate_silence
      : null
  const tone = interviewScoreTone(overall)

  const breakdown = screeningCategoryBreakdown(summary, evaluations)

  const reEvaluations = Array.isArray(analysis.re_evaluations) ? analysis.re_evaluations : []
  const canReEvaluate = Boolean(sessionId) && evaluations.length > 0

  return (
    <Panel
      title={panelTitle}
      actions={
        canReEvaluate ? (
          <Button
            variant="secondary"
            size="sm"
            icon="refresh"
            onClick={() => setShowReEvaluate(true)}
          >
            Re-evaluate
          </Button>
        ) : null
      }
    >
      <div className="space-y-md">
        {reEvaluations.length > 0 ? <EvaluationHistory reEvaluations={reEvaluations} /> : null}
        <FinalSummarySection
          summary={summary}
          overall={overall}
          lines={lines}
          evaluated={evaluated}
          incomplete={incomplete}
        />

        <div className="grid lg:grid-cols-[minmax(240px,300px)_minmax(0,1fr)] gap-lg items-start">
          <div className="lg:sticky lg:top-20 self-start">
            <Scorecard
              overall={overall}
              tone={tone}
              breakdown={breakdown}
              planned={planned}
              evaluated={evaluated}
              endBadge={endBadge}
              incomplete={incomplete}
              sessionStatus={analysis.session_status}
              summary={summary}
              recordingUrl={analysis.recording_url}
              recordingNote={analysis.recording_note}
              ourOutage={endedByOurOutage(terminationReason)}
              onReschedule={onReschedule}
            />
          </div>

          <div className="min-w-0">
            <p className="font-label-md text-label-md text-on-surface tracking-wide mb-xs">
              Evaluated questions
              <span className="text-on-surface-variant font-normal"> · {evaluated}</span>
            </p>
            {evaluations.length > 0 ? (
              <div className="rounded-xl border border-outline-variant/70 px-md bg-surface-container-lowest/60">
                {evaluations.map((evaluation) => (
                  <EvaluationRow
                    key={evaluation?.question_id ?? evaluation?.question}
                    evaluation={evaluation}
                  />
                ))}
              </div>
            ) : (
              <p className="text-body-sm text-on-surface-variant">
                No per-question evaluations yet.
              </p>
            )}
          </div>
        </div>

        <CandidateFeedbackSection feedback={analysis.candidate_feedback} />

        {transcript.length > 0 ? (
          <SectionToggle title="Full transcript" count={transcript.length} defaultOpen={false}>
            <div className="rounded-xl border border-outline-variant/70 px-md py-sm bg-surface-container-low/50">
              {transcript.map((turn, index) => (
                <TranscriptTurn key={`${turn?.interaction_type}-${index}`} turn={turn} />
              ))}
            </div>
          </SectionToggle>
        ) : null}
      </div>
      {canReEvaluate ? (
        <ReEvaluateScreeningModal
          open={showReEvaluate}
          onClose={() => setShowReEvaluate(false)}
          sessionId={sessionId}
          evaluations={evaluations}
          onDone={onReEvaluated}
        />
      ) : null}
    </Panel>
  )
}
