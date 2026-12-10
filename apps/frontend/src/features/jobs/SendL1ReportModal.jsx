import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Button } from '../../components/ui/Button'
import { Label, TextArea } from '../../components/ui/Input'
import { Modal } from '../../components/ui/Modal'
import { ApiError } from '../../lib/api/client'
import { cn } from '../../lib/cn'
import { sendL1ReportRequest } from './api'

const MAX_RECIPIENTS = 20
const EMAIL_RE = /^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$/

const INCLUDED = [
  { icon: 'person', text: 'Candidate details and contact' },
  { icon: 'insights', text: 'Screening score, fit verdict and category scores' },
  { icon: 'summarize', text: 'AI summary of strengths and concerns' },
  { icon: 'quiz', text: 'Each screening answer with its score and feedback' },
  { icon: 'format_list_numbered', text: 'The L1 / L2 questions prepared for this candidate' },
  { icon: 'link', text: 'Link to the full analysis, transcript and recording' },
]

/** Split "a@x.com, b@y.com" into unique addresses and the entries that aren't emails. */
export function parseEmails(raw) {
  const valid = []
  const invalid = []
  for (const part of String(raw || '').split(/[,;\n]/)) {
    const email = part.trim().replace(/^<|>$/g, '').trim().toLowerCase()
    if (!email) continue
    if (EMAIL_RE.test(email)) {
      if (!valid.includes(email)) valid.push(email)
    } else {
      invalid.push(part.trim())
    }
  }
  return { valid, invalid }
}

/**
 * Email the screening report + L1 questions to the people taking the L1
 * interview. Sent from the app's mail account with the HR user in Cc.
 */
export function SendL1ReportModal({
  open,
  onClose,
  applicationId,
  candidateLabel,
  defaultEmails = [],
  lastSentAt = null,
  onSent,
}) {
  const [emails, setEmails] = useState('')
  const [note, setNote] = useState('')
  const [sending, setSending] = useState(false)
  const [touched, setTouched] = useState(false)

  useEffect(() => {
    if (!open) return
    setEmails(defaultEmails.length ? defaultEmails.join(', ') : '')
    setNote('')
    setTouched(false)
    // Only when the dialog opens; later prop changes must not wipe typing.
  }, [open])

  const { valid, invalid } = useMemo(() => parseEmails(emails), [emails])
  const tooMany = valid.length > MAX_RECIPIENTS
  const error =
    invalid.length > 0
      ? `Not a valid email: ${invalid.join(', ')}`
      : tooMany
        ? `Send to at most ${MAX_RECIPIENTS} people at once`
        : valid.length === 0
          ? 'Enter at least one email address'
          : null

  async function onSubmit(event) {
    event.preventDefault()
    setTouched(true)
    if (error || sending) return
    setSending(true)
    try {
      const result = await sendL1ReportRequest(applicationId, {
        emails: valid.join(', '),
        note: note.trim() || undefined,
      })
      toast.success(result?.message || 'Report sent')
      onSent?.(result)
      onClose?.()
    } catch (err) {
      toast.error(err instanceof ApiError || err instanceof Error ? err.message : 'Failed to send report')
    } finally {
      setSending(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!sending) onClose?.()
      }}
      title="Send report to L1 panel"
    >
      <form onSubmit={onSubmit} className="space-y-md">
        <p className="text-body-sm text-on-surface-variant">
          Email {candidateLabel ? <strong className="text-on-surface">{candidateLabel}</strong> : 'the candidate'}
          {"'s"} screening report and L1 questions to the people taking the L1 interview.
          {lastSentAt ? ` Last sent ${lastSentAt}.` : ''}
        </p>

        <div>
          <Label htmlFor="l1-report-emails">L1 panel emails</Label>
          <TextArea
            id="l1-report-emails"
            rows={2}
            className="min-h-[64px]"
            value={emails}
            onChange={(e) => setEmails(e.target.value)}
            onBlur={() => setTouched(true)}
            placeholder="e.g. priya@joshsoftware.com, rohan@joshsoftware.com"
            aria-invalid={touched && Boolean(error)}
            aria-describedby="l1-report-emails-help"
          />
          <div id="l1-report-emails-help" className="mt-xs flex flex-wrap items-center gap-xs">
            {valid.map((email) => (
              <span
                key={email}
                className="inline-flex items-center gap-[2px] rounded-full bg-primary-container px-sm py-[2px] text-label-md text-on-primary-container"
              >
                <span className="material-symbols-outlined text-[14px]" aria-hidden>
                  mail
                </span>
                {email}
              </span>
            ))}
            <span
              className={cn(
                'text-label-md',
                touched && error ? 'text-error' : 'text-on-surface-variant',
              )}
            >
              {touched && error
                ? error
                : valid.length
                  ? `${valid.length} recipient${valid.length === 1 ? '' : 's'} · separate with commas`
                  : 'Separate addresses with commas'}
            </span>
          </div>
        </div>

        <div>
          <Label htmlFor="l1-report-note">Note to the panel (optional)</Label>
          <TextArea
            id="l1-report-note"
            rows={2}
            className="min-h-[64px]"
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="e.g. Please dig deeper into system design; the screening only touched on it."
          />
        </div>

        <div className="rounded-xl border border-outline-variant/70 bg-surface-container-low/60 p-md">
          <p className="font-label-md text-label-md text-on-surface mb-sm">The email includes</p>
          <ul className="grid gap-xs sm:grid-cols-2">
            {INCLUDED.map((item) => (
              <li key={item.text} className="flex items-start gap-xs text-body-sm text-on-surface-variant">
                <span className="material-symbols-outlined text-[18px] text-primary shrink-0" aria-hidden>
                  {item.icon}
                </span>
                {item.text}
              </li>
            ))}
          </ul>
          <p className="mt-sm text-label-md text-on-surface-variant">
            Sent from the EZScreen mail account. You are copied (Cc), and replies come to you.
          </p>
        </div>

        <div className="flex flex-wrap justify-end gap-sm">
          <Button type="button" variant="secondary" disabled={sending} onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" icon="send" loading={sending} disabled={touched && Boolean(error)}>
            Send report
          </Button>
        </div>
      </form>
    </Modal>
  )
}
