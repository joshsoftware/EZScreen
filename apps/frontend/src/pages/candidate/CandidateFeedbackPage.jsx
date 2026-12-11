import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { LogoMark } from '../../components/brand/LogoMark'
import { Alert } from '../../components/ui/Alert'
import { Button } from '../../components/ui/Button'
import { PageSkeleton } from '../../components/ui/Skeleton'
import { fetchFeedbackForm, submitFeedback } from '../../features/candidate/feedbackApi'
import { FEEDBACK_RATINGS, RATING_WORDS } from '../../features/candidate/feedbackQuestions'
import { ApiError } from '../../lib/api/client'
import { cn } from '../../lib/cn'

const TEXT_LIMIT = 2000

function RatingRow({ id, label, required, value, onChange }) {
  return (
    <fieldset className="space-y-xs">
      <legend className="text-body-md font-medium text-on-surface">
        {label}
        {required ? <span className="text-error"> *</span> : null}
      </legend>
      <div className="flex flex-wrap gap-xs" role="radiogroup" aria-label={label}>
        {RATING_WORDS.map((word, index) => {
          const rating = index + 1
          const selected = value === rating
          return (
            <button
              key={word}
              type="button"
              role="radio"
              aria-checked={selected}
              id={`${id}-${rating}`}
              onClick={() => onChange(selected && !required ? null : rating)}
              className={cn(
                'flex flex-col items-center min-w-[64px] rounded-lg border px-sm py-xs transition-colors',
                selected
                  ? 'border-primary bg-primary text-on-primary'
                  : 'border-outline-variant bg-surface-container-lowest text-on-surface hover:border-primary',
              )}
            >
              <span className="font-headline-sm text-[18px] leading-none">{rating}</span>
              <span className="text-[11px] mt-[2px]">{word}</span>
            </button>
          )
        })}
      </div>
    </fieldset>
  )
}

function TextQuestion({ id, label, value, onChange, placeholder }) {
  return (
    <div className="space-y-xs">
      <label htmlFor={id} className="block text-body-md font-medium text-on-surface">
        {label}
      </label>
      <textarea
        id={id}
        rows={3}
        maxLength={TEXT_LIMIT}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className="w-full rounded-lg border border-outline-variant bg-surface-container-lowest px-md py-sm text-body-sm text-on-surface focus:outline-none focus:border-primary"
      />
    </div>
  )
}

export function CandidateFeedbackPage() {
  const { token } = useParams()
  const [form, setForm] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [ratings, setRatings] = useState({})
  const [difficulties, setDifficulties] = useState('')
  const [comments, setComments] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState(null)
  const [done, setDone] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetchFeedbackForm(token)
      .then((data) => {
        if (!cancelled) setForm(data)
      })
      .catch((err) => {
        if (cancelled) return
        setLoadError(
          err instanceof ApiError && err.status === 404
            ? "This feedback link isn't valid. Please use the link shared in your interview's meeting chat."
            : "We couldn't load the feedback form. Please try again in a moment.",
        )
      })
    return () => {
      cancelled = true
    }
  }, [token])

  async function onSubmit(event) {
    event.preventDefault()
    setSubmitError(null)
    if (!ratings.overall_rating) {
      setSubmitError('Please rate your overall interview experience.')
      return
    }
    setSubmitting(true)
    try {
      await submitFeedback(token, {
        ...ratings,
        difficulties: difficulties.trim() || null,
        comments: comments.trim() || null,
      })
      setDone(true)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setDone(true)
      } else {
        setSubmitError(
          err instanceof ApiError ? err.message : "We couldn't send your feedback. Please try again.",
        )
      }
    } finally {
      setSubmitting(false)
    }
  }

  const thanks = done || form?.submitted
  const heading = form?.candidate_first_name
    ? `Hi ${form.candidate_first_name}, how was your interview?`
    : 'How was your interview?'
  const context = [form?.job_title, form?.organization_name].filter(Boolean).join(' · ')

  return (
    <div className="min-h-screen bg-surface text-on-surface antialiased">
      <header className="py-lg px-margin-mobile md:px-margin-desktop">
        <LogoMark subtitle="Interview feedback" />
      </header>
      <main className="px-margin-mobile md:px-margin-desktop pb-2xl">
        <div className="mx-auto w-full max-w-[640px]">
          {loadError ? (
            <Alert>{loadError}</Alert>
          ) : !form ? (
            <PageSkeleton />
          ) : thanks ? (
            <section className="rounded-xl border border-outline-variant bg-surface-container-lowest p-lg text-center space-y-sm">
              <span className="material-symbols-outlined text-primary text-[40px]">favorite</span>
              <h1 className="font-headline-md text-headline-md">Thank you for your feedback</h1>
              <p className="text-body-md text-on-surface-variant">
                It helps us make the AI interview better for every candidate. The hiring team will
                be in touch about next steps.
              </p>
            </section>
          ) : (
            <form
              onSubmit={onSubmit}
              noValidate
              className="rounded-xl border border-outline-variant bg-surface-container-lowest p-lg space-y-lg"
            >
              <div className="space-y-xs">
                <h1 className="font-headline-md text-headline-md">{heading}</h1>
                {context ? <p className="text-body-sm text-on-surface-variant">{context}</p> : null}
                <p className="text-body-sm text-on-surface-variant">
                  This form is optional and takes about a minute. Your answers don't affect your
                  screening result.
                </p>
              </div>

              {FEEDBACK_RATINGS.map((item) => (
                <RatingRow
                  key={item.key}
                  id={item.key}
                  label={item.question}
                  required={item.required}
                  value={ratings[item.key] ?? null}
                  onChange={(value) => setRatings((prev) => ({ ...prev, [item.key]: value }))}
                />
              ))}

              <TextQuestion
                id="difficulties"
                label="What technical difficulties, if any, did you face during the interview?"
                placeholder="E.g. trouble hearing the questions, being cut off, the bot not hearing you…"
                value={difficulties}
                onChange={setDifficulties}
              />
              <TextQuestion
                id="comments"
                label="Any suggestions or comments you'd like to share?"
                value={comments}
                onChange={setComments}
              />

              {submitError ? <Alert>{submitError}</Alert> : null}

              <Button type="submit" disabled={submitting}>
                {submitting ? 'Sending…' : 'Send feedback'}
              </Button>
            </form>
          )}
        </div>
      </main>
    </div>
  )
}
