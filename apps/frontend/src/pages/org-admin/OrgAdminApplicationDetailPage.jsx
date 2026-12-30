import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import {
  cancelInterviewSessionRequest,
  markTechnicalFailureRequest,
  rejectApplicationRequest,
  rerunJobFitRequest,
  selectForL1Request,
} from '../../features/jobs/api'
import {
  useApplicationQuery,
  useApplicationTimelineQuery,
  useInterviewAnalysisQuery,
  useInterviewSessionQuery,
  useJobQuery,
  useJobQueryClient,
} from '../../features/jobs/useJobQueries'
import { ApplicationDetailPanel } from '../../features/jobs/ApplicationDetailPanel'
import { CandidateScreeningQuestionsPanel } from '../../features/jobs/CandidateScreeningQuestionsPanel'
import { InterviewAnalysisPanel, interviewAnalysisHeader } from '../../features/jobs/InterviewAnalysisPanel'
import { PreviousInterviewsPanel } from '../../features/jobs/PreviousInterviewsPanel'
import { ResumePreviewButton } from '../../features/jobs/ResumeActions'
import { SendL1ReportModal } from '../../features/jobs/SendL1ReportModal'
import { formatDateTime } from '../../features/jobs/jobFields'
import { useOrgSettings } from '../../features/org-admin/OrgSettingsContext'
import {
  applicantTab,
  canCancelScreening,
  canRerunJobFit,
  canMarkTechnicalFailure,
  canRescheduleScreening,
  canScheduleScreening,
  canSelectForL1,
  canShowInterviewAnalysis,
  candidateInitials,
  candidateName,
  fitLabel,
  fitTone,
  formatApplicationStatus,
  OUTAGE_STATUS_LABEL,
  interviewSessionIdFromTimeline,
  isRejectedStatus,
  isScreeningLive,
  rejectionStatusFor,
  resolveMatchScore,
  screeningSlotFromTimeline,
} from '../../features/jobs/applicationFields'
import { ApiError } from '../../lib/api/client'
import { ActionMenu } from '../../components/ui/ActionMenu'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Input } from '../../components/ui/Input'
import { Modal } from '../../components/ui/Modal'
import { PageHeader } from '../../components/ui/PageHeader'
import { PageSkeleton } from '../../components/ui/Skeleton'

const ScheduleScreeningModal = lazy(() =>
  import('../../features/jobs/ScheduleScreeningModal').then((mod) => ({
    default: mod.ScheduleScreeningModal,
  })),
)

const SCREENING_POLL_MS = 10_000

export function OrgAdminApplicationDetailPage() {
  const { jobId = '', applicationId = '' } = useParams()
  const { fitLabels } = useOrgSettings()
  const {
    invalidateApplication,
    invalidateApplicationTimeline,
    invalidateInterviewAnalysis,
    invalidateInterviewSession,
    invalidateJobApplicants,
  } = useJobQueryClient()
  const [rerunning, setRerunning] = useState(false)
  const [rejecting, setRejecting] = useState(false)
  const [showRejectConfirm, setShowRejectConfirm] = useState(false)
  const [showSchedule, setShowSchedule] = useState(false)
  const [showReschedule, setShowReschedule] = useState(false)
  const [rejectReason, setRejectReason] = useState('')
  const [showSelectL1, setShowSelectL1] = useState(false)
  const [selectingL1, setSelectingL1] = useState(false)
  const [showSendReport, setShowSendReport] = useState(false)
  const [showTechFailure, setShowTechFailure] = useState(false)
  const [techFailureReason, setTechFailureReason] = useState('')
  const [markingFailure, setMarkingFailure] = useState(false)
  const [showCancelScreening, setShowCancelScreening] = useState(false)
  const [cancelReason, setCancelReason] = useState('')
  const [notifyCandidateOnCancel, setNotifyCandidateOnCancel] = useState(true)
  const [cancellingScreening, setCancellingScreening] = useState(false)

  const {
    data: job,
    isLoading: jobLoading,
    error: jobError,
  } = useJobQuery(jobId)

  const {
    data: timeline = [],
    isLoading: timelineLoading,
    error: timelineQueryError,
    refetch: refetchTimeline,
  } = useApplicationTimelineQuery(applicationId, {
    refetchInterval: (query) =>
      isScreeningLive(query.state.data) ? SCREENING_POLL_MS : false,
  })

  const screeningLive = isScreeningLive(timeline)

  const {
    data: detail,
    isLoading: detailLoading,
    error: detailError,
    refetch: refetchDetail,
  } = useApplicationQuery(applicationId, {
    refetchInterval: screeningLive ? SCREENING_POLL_MS : false,
  })

  const mismatch =
    detail && detail.job_description_id !== jobId
      ? 'Application does not belong to this job'
      : null

  const loading = jobLoading || detailLoading
  const error =
    mismatch ||
    (detailError
      ? detailError instanceof ApiError
        ? detailError.message
        : 'Failed to load application'
      : null) ||
    (jobError
      ? jobError instanceof ApiError
        ? jobError.message
        : 'Failed to load job'
      : null)

  // Back to the list on the tab this applicant is in (the list opens on Scored).
  const applicantsHref = detail
    ? `/org-admin/jobs/${jobId}?tab=${applicantTab(detail)}#applicants`
    : `/org-admin/jobs/${jobId}#applicants`
  const score = resolveMatchScore(detail)
  const busy = rerunning || rejecting || selectingL1 || markingFailure || cancellingScreening
  // Rerun fit is offered only until a screening is scheduled (not after it,
  // nor once rejected).
  const showRerun =
    Boolean(detail?.parsed_resume) && !mismatch && canRerunJobFit(detail, timeline)
  const canRerun = showRerun && !busy
  const showScheduleBtn =
    Boolean(detail) && !mismatch && canScheduleScreening(detail, timeline)
  const screeningSlot = screeningSlotFromTimeline(timeline, detail?.email)
  const rejectionStatus = mismatch ? null : rejectionStatusFor(detail, timeline)
  const showReject = rejectionStatus != null
  // After the screening: HR decides between L1 and Reject (reason required).
  const screeningDecision = rejectionStatus === 'rejected_screening'
  const showSelectL1Btn = Boolean(detail) && !mismatch && canSelectForL1(detail, timeline)
  const isL1Selected = detail?.status === 'shortlist_for_l1'
  const lastL1Report = [...(Array.isArray(timeline) ? timeline : [])]
    .reverse()
    .find((event) => event.event_type === 'l1_report_sent')
  const lastL1Recipients = Array.isArray(lastL1Report?.metadata?.recipients)
    ? lastL1Report.metadata.recipients.filter((email) => typeof email === 'string')
    : []
  const sessionId =
    screeningSlot?.sessionId ?? interviewSessionIdFromTimeline(timeline, detail?.email)

  const {
    data: interviewSession,
    isLoading: sessionLoading,
    error: sessionError,
  } = useInterviewSessionQuery(sessionId, {
    // While the screening is live its status changes (rescheduled ->
    // in_progress -> completed) and decides Reschedule; also show an earlier
    // attempt's recording once it has been copied.
    refetchInterval: (query) => {
      if (screeningLive) return SCREENING_POLL_MS
      return query.state.data?.previous_attempts?.some((attempt) =>
        ['pending', 'in_progress'].includes(attempt.recording_status),
      )
        ? 30_000
        : false
    },
  })

  // The timeline (polled) shows the attempt ended before the session and its
  // analysis are refetched: reload both, or the page keeps the pre-interview
  // status and still offers Reschedule after a scored interview.
  const wasScreeningLiveRef = useRef(screeningLive)
  useEffect(() => {
    if (wasScreeningLiveRef.current && !screeningLive && sessionId) {
      void invalidateInterviewSession(sessionId)
      void invalidateInterviewAnalysis(sessionId)
    }
    wasScreeningLiveRef.current = screeningLive
  }, [screeningLive, sessionId, invalidateInterviewSession, invalidateInterviewAnalysis])

  const showAnalysis = canShowInterviewAnalysis(timeline, interviewSession?.status)
  const interviewLive = interviewSession?.status === 'in_progress'
  const {
    data: interviewAnalysis,
    isLoading: analysisLoading,
    error: analysisError,
    isError: analysisIsError,
  } = useInterviewAnalysisQuery(sessionId, {
    // Also while live: whether anything is scored yet decides Reschedule.
    enabled: Boolean(sessionId) && (showAnalysis || interviewLive),
    refetchInterval: interviewLive ? 15000 : false,
    retry: (failureCount, err) => {
      if (err instanceof ApiError && err.status === 404) return false
      return failureCount < 2
    },
  })

  const screeningHeader = interviewAnalysisHeader(interviewAnalysis)

  // Answers scored in this attempt: a completed interview with none scored
  // (silence, candidate left) can be rescheduled. No analysis row = none.
  const analysisEvaluations = interviewAnalysis?.analysis_result?.evaluations
  const scoredAnswers = Array.isArray(analysisEvaluations)
    ? analysisEvaluations.length
    : analysisError instanceof ApiError && analysisError.status === 404
      ? 0
      : null
  const endReason = interviewAnalysis?.analysis_result?.final_summary?.termination_reason ?? null
  const statusText = formatApplicationStatus(
    detail?.status,
    detail?.source,
    timeline,
    undefined,
    endReason,
  )
  const showRescheduleBtn =
    Boolean(detail) &&
    !mismatch &&
    canRescheduleScreening(detail, timeline, {
      sessionStatus: interviewSession?.status,
      scoredAnswers,
      endReason,
    })

  const showCancelScreeningBtn =
    Boolean(detail) &&
    !mismatch &&
    Boolean(sessionId) &&
    canCancelScreening(detail, timeline, interviewSession?.status)

  // The interview broke for a technical reason (e.g. speech recognition
  // stopped): HR marks it failed so it can be rescheduled; a rejection on it
  // is reverted.
  const showTechFailureBtn =
    Boolean(detail) &&
    !mismatch &&
    Boolean(sessionId) &&
    canMarkTechnicalFailure(detail, interviewSession?.status)

  async function reload() {
    await Promise.all([refetchDetail(), refetchTimeline()])
  }

  async function refreshAfterAction(session) {
    const nextSessionId = session?.id || sessionId
    await Promise.all([
      invalidateApplication(applicationId),
      invalidateApplicationTimeline(applicationId),
      invalidateJobApplicants(jobId),
      nextSessionId ? invalidateInterviewSession(nextSessionId) : Promise.resolve(),
      // A reschedule clears an unscored attempt's analysis.
      nextSessionId ? invalidateInterviewAnalysis(nextSessionId) : Promise.resolve(),
    ])
    await reload()
  }

  async function onRerun() {
    if (!detail || busy) return
    setRerunning(true)
    try {
      await rerunJobFitRequest(jobId, detail.id)
      toast.success('Job-fit recalculated')
      await refreshAfterAction()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to rerun fit')
    } finally {
      setRerunning(false)
    }
  }

  async function onSelectForL1() {
    if (!detail || busy) return
    setSelectingL1(true)
    try {
      await selectForL1Request(detail.id)
      toast.success('Selected for L1. Send the report to the L1 panel next.')
      setShowSelectL1(false)
      await refreshAfterAction()
      setShowSendReport(true)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to select for L1')
    } finally {
      setSelectingL1(false)
    }
  }

  async function onReject() {
    if (!detail || busy) return
    if (screeningDecision && !rejectReason.trim()) {
      toast.error('Add a reason for rejecting after the screening')
      return
    }
    setRejecting(true)
    try {
      await rejectApplicationRequest(detail.id, {
        reason: rejectReason.trim() || undefined,
      })
      toast.success('Applicant rejected')
      setShowRejectConfirm(false)
      setRejectReason('')
      await refreshAfterAction()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to reject applicant')
    } finally {
      setRejecting(false)
    }
  }

  async function onCancelScreening() {
    if (!sessionId || busy) return
    setCancellingScreening(true)
    try {
      const session = await cancelInterviewSessionRequest(sessionId, {
        reason: cancelReason.trim() || undefined,
        notify_candidate: notifyCandidateOnCancel,
      })
      toast.success('Screening cancelled. You can reschedule it or reject the applicant.')
      setShowCancelScreening(false)
      setCancelReason('')
      setNotifyCandidateOnCancel(true)
      await refreshAfterAction(session)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to cancel the screening')
    } finally {
      setCancellingScreening(false)
    }
  }

  async function onMarkTechnicalFailure() {
    if (!sessionId || busy) return
    const reason = techFailureReason.trim()
    if (reason.length < 3) {
      toast.error('Add a short reason')
      return
    }
    setMarkingFailure(true)
    try {
      const session = await markTechnicalFailureRequest(sessionId, { reason })
      toast.success('Marked as a technical failure. You can reschedule the screening now.')
      setShowTechFailure(false)
      setTechFailureReason('')
      await refreshAfterAction(session)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to mark the screening as failed')
    } finally {
      setMarkingFailure(false)
    }
  }

  if (loading) {
    return <PageSkeleton />
  }

  if (error && (!detail || mismatch)) {
    return (
      <div>
        <PageHeader
          breadcrumb={
            <p className="text-label-md text-secondary">
              <Link to="/org-admin/jobs" className="hover:underline">
                Jobs
              </Link>
              {' / '}
              <Link to={applicantsHref} className="hover:underline">
                Applicants
              </Link>
            </p>
          }
          title="Applicant"
        />
        <Alert>{error}</Alert>
        <div className="mt-md">
          <Button variant="secondary" size="sm" to={applicantsHref}>
            Back to job
          </Button>
        </div>
      </div>
    )
  }

  const moreItems = [
    showScheduleBtn
      ? {
          id: 'schedule',
          label: 'Schedule screening',
          icon: 'event',
          disabled: busy,
          onSelect: () => setShowSchedule(true),
        }
      : null,
    showRescheduleBtn
      ? {
          id: 'reschedule',
          label: 'Reschedule screening',
          icon: 'event_repeat',
          disabled: busy,
          onSelect: () => setShowReschedule(true),
        }
      : null,
    showRerun
      ? {
          id: 'rerun',
          label: 'Rerun fit',
          icon: 'replay',
          disabled: !canRerun,
          loading: rerunning,
          onSelect: onRerun,
        }
      : null,
  ].filter(Boolean)

  return (
    <div className="space-y-lg">
      <PageHeader
        breadcrumb={
          <p className="text-label-md text-secondary">
            <Link to="/org-admin/jobs" className="hover:underline">
              Jobs
            </Link>
            {' / '}
            <Link to={applicantsHref} className="hover:underline">
              {job?.title || 'Job'}
            </Link>
            {' / Applicants'}
          </p>
        }
        title={
          <div className="flex items-center gap-md">
            <div className="w-14 h-14 rounded-full bg-primary-container text-on-primary-container flex items-center justify-center font-headline-sm">
              {candidateInitials(detail)}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-sm">
                <h1 className="font-headline-md text-headline-md text-on-surface">
                  {candidateName(detail)}
                </h1>
                {screeningHeader ? (
                  <Badge tone={screeningHeader.tone} className="text-body-sm px-md py-xs">
                    Screening ·{' '}
                    {screeningHeader.overall != null
                      ? `${screeningHeader.overall.toFixed(1)}/10`
                      : '—'}{' '}
                    · {screeningHeader.label}
                  </Badge>
                ) : null}
              </div>
              <p className="text-body-sm text-on-surface-variant mt-xs">
                {[
                  detail?.email,
                  detail?.phone,
                  detail?.candidate_yoe != null ? `${detail.candidate_yoe} YOE` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            </div>
          </div>
        }
        actions={
          <div className="flex flex-wrap items-center gap-sm">
            <Badge tone={fitTone(score, fitLabels)}>
              {fitLabel(score, fitLabels)}
            </Badge>
            <Badge
              tone={
                isRejectedStatus(detail.status) || statusText === OUTAGE_STATUS_LABEL
                  ? 'danger'
                  : detail.status === 'shortlist_for_l1'
                    ? 'success'
                    : 'info'
              }
            >
              Status · {statusText}
            </Badge>
            <ResumePreviewButton
              applicationId={detail.id}
              hasResume={Boolean(detail.has_resume)}
              fileName={detail.resume_file_name}
            />
            {showSelectL1Btn ? (
              <Button
                size="sm"
                icon="how_to_reg"
                disabled={busy}
                onClick={() => setShowSelectL1(true)}
              >
                Select for L1
              </Button>
            ) : null}
            {showReject ? (
              <Button
                size="sm"
                variant="secondary"
                icon="person_off"
                disabled={busy}
                onClick={() => setShowRejectConfirm(true)}
              >
                Reject
              </Button>
            ) : null}
            {showTechFailureBtn ? (
              <Button
                size="sm"
                variant="secondary"
                icon="report"
                disabled={busy}
                onClick={() => setShowTechFailure(true)}
              >
                {detail.status === 'rejected_screening'
                  ? 'Revert rejection (technical failure)'
                  : 'Mark as technical failure'}
              </Button>
            ) : null}
            {isL1Selected ? (
              <Button size="sm" icon="send" onClick={() => setShowSendReport(true)}>
                {lastL1Report ? 'Send report again' : 'Send report to L1 panel'}
              </Button>
            ) : null}
            <ActionMenu items={moreItems} />
          </div>
        }
      />

      <InterviewAnalysisPanel
        visible={showAnalysis}
        attemptNumber={interviewSession?.attempt_number}
        sessionId={sessionId}
        onReEvaluated={() => (sessionId ? invalidateInterviewAnalysis(sessionId) : undefined)}
        onReschedule={showRescheduleBtn && !busy ? () => setShowReschedule(true) : null}
        analysis={interviewAnalysis}
        loading={Boolean(sessionId) && showAnalysis && analysisLoading}
        error={
          analysisIsError && !(analysisError instanceof ApiError && analysisError.status === 404)
            ? analysisError instanceof ApiError
              ? analysisError.message
              : 'Failed to load screening analysis'
            : null
        }
      />

      <PreviousInterviewsPanel attempts={interviewSession?.previous_attempts} />

      <ApplicationDetailPanel
        jobId={jobId}
        detail={detail}
        loading={false}
        error={null}
        timeline={timeline}
        timelineLoading={timelineLoading}
        timelineError={
          timelineQueryError
            ? timelineQueryError instanceof ApiError
              ? timelineQueryError.message
              : 'Failed to load timeline'
            : null
        }
        scheduleAction={{
          visible: showScheduleBtn,
          disabled: busy,
          onClick: () => setShowSchedule(true),
        }}
        rescheduleAction={{
          visible: showRescheduleBtn,
          disabled: busy,
          onClick: () => setShowReschedule(true),
        }}
        cancelAction={{
          visible: showCancelScreeningBtn,
          disabled: busy,
          onClick: () => setShowCancelScreening(true),
        }}
        onRerunComplete={reload}
      />

      <CandidateScreeningQuestionsPanel
        scheduled={Boolean(sessionId)}
        questions={interviewSession?.generated_questions}
        evaluations={analysisEvaluations}
        loading={Boolean(sessionId) && sessionLoading}
        error={
          sessionError
            ? sessionError instanceof ApiError
              ? sessionError.message
              : 'Failed to load screening questions'
            : null
        }
      />

      {showSchedule || showReschedule ? (
        <Suspense fallback={null}>
          <ScheduleScreeningModal
            open={showSchedule || showReschedule}
            onClose={() => {
              setShowSchedule(false)
              setShowReschedule(false)
            }}
            mode={showReschedule ? 'reschedule' : 'schedule'}
            applicationId={detail.id}
            sessionId={screeningSlot?.sessionId ?? null}
            initialSlot={showReschedule ? screeningSlot : null}
            candidateLabel={candidateName(detail)}
            candidateEmail={detail.email || null}
            onScheduled={refreshAfterAction}
          />
        </Suspense>
      ) : null}

      <Modal
        open={showRejectConfirm}
        onClose={() => {
          if (!rejecting) {
            setShowRejectConfirm(false)
            setRejectReason('')
          }
        }}
        title="Reject this applicant?"
      >
        <p className="text-body-sm text-on-surface-variant mb-md">
          {rejectionStatus === 'rejected_screening'
            ? 'This marks the application as Rejected Screening, based on the screening interview,'
            : 'This marks the application as Rejected Low Score, based on the job analysis score,'}{' '}
          and updates the screening timeline.{' '}
          {screeningDecision
            ? 'Add the reason; it is shown in the Rejected tab.'
            : 'You can add an optional reason for your records.'}
        </p>
        <Input
          id="reject-reason"
          label={screeningDecision ? 'Reason (shown in the Rejected tab)' : 'Reason (optional)'}
          required={screeningDecision}
          value={rejectReason}
          onChange={(event) => setRejectReason(event.target.value)}
          placeholder="e.g. Experience gap on must-have skills"
        />
        <div className="flex flex-wrap justify-end gap-sm mt-md">
          <Button
            variant="secondary"
            disabled={rejecting}
            onClick={() => {
              setShowRejectConfirm(false)
              setRejectReason('')
            }}
          >
            Cancel
          </Button>
          <Button
            variant="danger"
            icon="person_off"
            loading={rejecting}
            disabled={screeningDecision && !rejectReason.trim()}
            onClick={onReject}
          >
            Reject applicant
          </Button>
        </div>
      </Modal>

      <Modal
        open={showCancelScreening}
        onClose={() => {
          if (!cancellingScreening) {
            setShowCancelScreening(false)
            setCancelReason('')
            setNotifyCandidateOnCancel(true)
          }
        }}
        title="Cancel this screening?"
      >
        <p className="text-body-sm text-on-surface-variant mb-md">
          The AI interviewer won&apos;t join and the calendar invite is removed. You can then
          reschedule the screening or reject the applicant (Rejected Low Score).
        </p>
        <Input
          id="cancel-screening-reason"
          label="Reason (optional)"
          value={cancelReason}
          onChange={(event) => setCancelReason(event.target.value)}
          placeholder="e.g. Position filled"
        />
        <label className="flex items-start gap-sm text-body-sm text-on-surface mt-md">
          <input
            type="checkbox"
            className="mt-[3px]"
            checked={notifyCandidateOnCancel}
            disabled={cancellingScreening}
            onChange={(event) => setNotifyCandidateOnCancel(event.target.checked)}
          />
          <span>
            Send cancellation email to the candidate
            <span className="block text-label-md text-on-surface-variant">
              {notifyCandidateOnCancel
                ? 'Everyone invited, the candidate included, gets a cancellation email.'
                : 'No one is emailed. Let the candidate know yourself if needed.'}
            </span>
          </span>
        </label>
        <div className="flex flex-wrap justify-end gap-sm mt-md">
          <Button
            variant="secondary"
            disabled={cancellingScreening}
            onClick={() => {
              setShowCancelScreening(false)
              setCancelReason('')
              setNotifyCandidateOnCancel(true)
            }}
          >
            Keep screening
          </Button>
          <Button icon="event_busy" loading={cancellingScreening} onClick={onCancelScreening}>
            Cancel screening
          </Button>
        </div>
      </Modal>

      <Modal
        open={showTechFailure}
        onClose={() => {
          if (!markingFailure) {
            setShowTechFailure(false)
            setTechFailureReason('')
          }
        }}
        title={
          detail.status === 'rejected_screening'
            ? 'Revert rejection: screening had a technical failure?'
            : 'Mark screening as a technical failure?'
        }
      >
        <p className="text-body-sm text-on-surface-variant mb-md">
          Use this when the interview broke for a technical reason, not because of the
          candidate (for example the bot stopped hearing them). The screening is marked
          as failed, its score is not used
          {detail.status === 'rejected_screening'
            ? ', the rejection is reverted and the candidate moves back to Interviews'
            : ''}
          , and you can reschedule it.
        </p>
        <Input
          id="technical-failure-reason"
          label="What went wrong"
          required
          value={techFailureReason}
          onChange={(event) => setTechFailureReason(event.target.value)}
          placeholder="e.g. Bot stopped hearing the candidate (speech service limit)"
        />
        <div className="flex flex-wrap justify-end gap-sm mt-md">
          <Button
            variant="secondary"
            disabled={markingFailure}
            onClick={() => {
              setShowTechFailure(false)
              setTechFailureReason('')
            }}
          >
            Cancel
          </Button>
          <Button
            icon="report"
            loading={markingFailure}
            disabled={techFailureReason.trim().length < 3}
            onClick={onMarkTechnicalFailure}
          >
            {detail.status === 'rejected_screening' ? 'Revert rejection' : 'Mark as failed'}
          </Button>
        </div>
      </Modal>

      <Modal
        open={showSelectL1}
        onClose={() => {
          if (!selectingL1) setShowSelectL1(false)
        }}
        title="Select for L1 interview?"
      >
        <p className="text-body-sm text-on-surface-variant mb-md">
          {candidateName(detail)} will proceed to the L1 interview round.
        </p>
        <div className="flex flex-wrap justify-end gap-sm mt-md">
          <Button
            variant="secondary"
            disabled={selectingL1}
            onClick={() => setShowSelectL1(false)}
          >
            Cancel
          </Button>
          <Button icon="how_to_reg" loading={selectingL1} onClick={onSelectForL1}>
            Select for L1
          </Button>
        </div>
      </Modal>

      <SendL1ReportModal
        open={showSendReport}
        onClose={() => setShowSendReport(false)}
        applicationId={detail.id}
        candidateLabel={candidateName(detail)}
        defaultEmails={lastL1Recipients}
        lastSentAt={lastL1Report?.created_at ? formatDateTime(lastL1Report.created_at) : null}
        onSent={() => refreshAfterAction()}
      />
    </div>
  )
}
