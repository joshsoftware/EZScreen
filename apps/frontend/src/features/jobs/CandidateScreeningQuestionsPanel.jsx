import { useMemo, useState } from 'react'
import { Alert } from '../../components/ui/Alert'
import { Panel } from '../../components/ui/PageHeader'
import { Skeleton } from '../../components/ui/Skeleton'
import { cn } from '../../lib/cn'

const FILTERS = [
  { id: 'all', label: 'All', match: null },
  { id: 'must_have', label: 'Must-have', match: ['must_have', 'must_have_matched'] },
  { id: 'good_to_have', label: 'Good to have', match: ['good_to_have'] },
  { id: 'experience_domain', label: 'Role & domain', match: ['experience_domain'] },
  { id: 'lacking_skill', label: 'Skill gaps', match: ['lacking_skill'] },
]

const DEPTH_LABELS = {
  aware: 'Awareness',
  partial_depth: 'Partial depth',
  full_depth: 'Full depth',
}

function categoryBucket(category) {
  const found = FILTERS.find((f) => f.match?.includes(category))
  return found?.id || 'all'
}

function questionList(raw) {
  if (!Array.isArray(raw)) return []
  return raw.filter((q) => q && typeof q === 'object' && q.question)
}

function questionSets(raw) {
  if (Array.isArray(raw)) return { screening: questionList(raw), l1l2: null }
  if (raw && typeof raw === 'object') {
    const screening = Array.isArray(raw.screening)
      ? questionList(raw.screening)
      : questionList(raw.questions)
    const l1l2 = Array.isArray(raw.l1_l2) ? questionList(raw.l1_l2) : null
    return { screening, l1l2 }
  }
  return { screening: [], l1l2: null }
}

function questionKey(text) {
  return String(text || '').trim().replace(/\s+/g, ' ').toLowerCase()
}

function ordinal(n) {
  const mod100 = n % 100
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`
  return `${n}${{ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th'}`
}

/**
 * Which planned questions the bot has asked, and in what order. The bot picks
 * questions by category, not in list order; each saved evaluation stores the
 * planned question's exact text, so it is matched on that.
 */
function askedOrderByQuestion(questions, evaluations) {
  const order = new Map()
  if (!Array.isArray(evaluations)) return order
  const byText = new Map()
  questions.forEach((q, i) => {
    const key = questionKey(q.question)
    if (!byText.has(key)) byText.set(key, q.id ?? `idx-${i}`)
  })
  evaluations.forEach((evaluation, i) => {
    const id = byText.get(questionKey(evaluation?.question))
    if (id != null && !order.has(id)) order.set(id, i + 1)
  })
  return order
}

/**
 * Read-only list of per-candidate screening questions from the interview session.
 */
export function CandidateScreeningQuestionsPanel({
  questions: rawQuestions,
  loading = false,
  error = null,
  scheduled = false,
  evaluations = null,
}) {
  const [filter, setFilter] = useState('all')
  const [round, setRound] = useState('screening')

  const sets = useMemo(() => questionSets(rawQuestions), [rawQuestions])
  const showingL1 = round === 'l1_l2' && sets.l1l2
  const questions = useMemo(() => {
    const list = showingL1 ? sets.l1l2 : sets.screening
    return [...list].sort((a, b) => (a.id ?? 0) - (b.id ?? 0))
  }, [sets, showingL1])

  const askedOrder = useMemo(
    () => (showingL1 ? new Map() : askedOrderByQuestion(questions, evaluations)),
    [questions, evaluations, showingL1],
  )

  const filtered = useMemo(() => {
    if (filter === 'all') return questions
    const cat = FILTERS.find((c) => c.id === filter)
    if (!cat?.match) return questions
    return questions.filter((q) => cat.match.includes(categoryBucket(q.category)))
  }, [questions, filter])

  const counts = useMemo(() => {
    const map = { all: questions.length }
    for (const cat of FILTERS) {
      if (!cat.match) continue
      map[cat.id] = questions.filter((q) =>
        cat.match.includes(categoryBucket(q.category)),
      ).length
    }
    return map
  }, [questions])

  if (!scheduled && !loading) {
    return (
      <Panel title="Screening questions">
        <p className="text-body-sm text-on-surface-variant">
          Questions are generated from this job and the candidate&apos;s resume when you schedule
          AI screening.
        </p>
      </Panel>
    )
  }

  if (loading) {
    return (
      <Panel title="Screening questions">
        <Skeleton className="h-32 rounded-xl" />
      </Panel>
    )
  }

  if (error) {
    return (
      <Panel title="Screening questions">
        <Alert>{error}</Alert>
      </Panel>
    )
  }

  if (questions.length === 0) {
    return (
      <Panel title="Screening questions">
        <p className="text-body-sm text-on-surface-variant rounded-xl border border-dashed border-outline-variant px-md py-lg text-center">
          No questions on this screening session yet.
        </p>
      </Panel>
    )
  }

  return (
    <Panel title="Screening questions">
      {sets.l1l2 ? (
        <div className="mb-md flex flex-wrap gap-xs">
          <button
            type="button"
            onClick={() => setRound('screening')}
            className={cn(
              'rounded-full px-3 py-1 text-label-sm transition-colors',
              !showingL1
                ? 'bg-primary text-white'
                : 'bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest',
            )}
          >
            Screening
          </button>
          <button
            type="button"
            onClick={() => setRound('l1_l2')}
            className={cn(
              'rounded-full px-3 py-1 text-label-sm transition-colors',
              showingL1
                ? 'bg-primary text-white'
                : 'bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest',
            )}
          >
            L1 / L2
          </button>
        </div>
      ) : null}

      <p className="text-body-sm text-on-surface-variant mb-md">
        {showingL1
          ? `${questions.length} deeper questions kept for L1 and L2. The screening interviewer does not ask these.`
          : sets.l1l2
            ? `${questions.length} short questions tailored to this candidate. Each answer should take under a minute. The AI interviewer asks from this set.`
            : `${questions.length} questions tailored to this candidate's resume and the job description. The AI interviewer will ask from this set.`}
        {askedOrder.size > 0 ? (
          <span className="ml-1 inline-flex items-center gap-1 font-medium text-emerald-700">
            <span className="material-symbols-outlined text-[16px]" aria-hidden>
              check_circle
            </span>
            {askedOrder.size} of {questions.length} asked
          </span>
        ) : null}
      </p>

      <div className="mb-md flex flex-wrap gap-xs">
        {FILTERS.filter((c) => c.id === 'all' || counts[c.id] > 0).map((cat) => (
          <button
            key={cat.id}
            type="button"
            onClick={() => setFilter(cat.id)}
            className={cn(
              'rounded-full px-3 py-1 text-label-sm transition-colors',
              filter === cat.id
                ? 'bg-primary text-white'
                : 'bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest',
            )}
          >
            {cat.label}
            <span className="ml-1 opacity-80">{counts[cat.id] ?? 0}</span>
          </button>
        ))}
      </div>

      <ul className="max-h-[28rem] space-y-1 overflow-y-auto rounded-xl border border-outline-variant/60 bg-surface-container-lowest/50 p-sm">
        {filtered.map((question, idx) => {
          const askedAs = askedOrder.get(question.id ?? `idx-${questions.indexOf(question)}`)
          return (
          <li
            key={question.id ?? idx}
            className="rounded-lg px-sm py-sm hover:bg-surface-container-low/80"
          >
            <div className="flex flex-wrap items-baseline gap-xs mb-xs">
              {askedAs ? (
                <span
                  className="material-symbols-outlined self-center text-[18px] text-emerald-600"
                  title={`Asked ${ordinal(askedAs)} in the screening`}
                  aria-label="Asked"
                >
                  check_circle
                </span>
              ) : null}
              <span className="text-label-sm text-on-surface-variant">
                {question.id ?? idx + 1}.
              </span>
              {question.skill_focus ? (
                <span className="text-label-sm text-secondary">{question.skill_focus}</span>
              ) : null}
              {question.answer_depth && DEPTH_LABELS[question.answer_depth] ? (
                <span className="text-label-sm text-on-surface-variant">
                  · {DEPTH_LABELS[question.answer_depth]}
                </span>
              ) : null}
              {askedAs ? (
                <span className="text-label-sm font-medium text-emerald-700">
                  · Asked {ordinal(askedAs)}
                </span>
              ) : null}
            </div>
            <p className="text-body-sm text-on-surface">{question.question}</p>
          </li>
          )
        })}
      </ul>
    </Panel>
  )
}
