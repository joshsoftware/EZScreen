import { useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { JobForm } from '../../features/jobs/JobForm'
import { JobSkillsEditor } from '../../features/jobs/JobSkillsEditor'
import { createJobRequest, getJobRequest, updateJobRequest } from '../../features/jobs/api'
import { useJobQueryClient } from '../../features/jobs/useJobQueries'
import { EMPTY_JOB_FORM, jobToFormValues } from '../../features/jobs/jobFields'
import { syncSkillsAfterReparse } from '../../features/jobs/jobParsedFields'
import { ApiError } from '../../lib/api/client'
import { PageHeader, Panel } from '../../components/ui/PageHeader'

function StepLabel({ n, label, active }) {
  return (
    <span className={active ? 'text-on-surface' : 'text-on-surface-variant'}>
      <span className="font-medium">{n}</span> {label}
    </span>
  )
}

export function OrgAdminJobCreatePage() {
  const navigate = useNavigate()
  const location = useLocation()
  const { setJobData, invalidateJob } = useJobQueryClient()
  const cloneInitialValues = location.state?.cloneInitialValues
  const isClone = Boolean(cloneInitialValues)
  const paramImport = location.state?.paramImport ?? null
  const isParamImport = Boolean(paramImport?.paramJobId)
  const [step, setStep] = useState(1)
  const [submitting, setSubmitting] = useState(false)
  const [skillsError, setSkillsError] = useState(null)
  const [job, setJob] = useState(null)
  const [skills, setSkills] = useState({ must_have: [], good_to_have: [] })
  const [detailsInitial] = useState(() => {
    if (cloneInitialValues && typeof cloneInitialValues === 'object') {
      return { ...EMPTY_JOB_FORM, ...cloneInitialValues, status: 'draft' }
    }
    if (isParamImport && paramImport.initialValues) {
      return { ...EMPTY_JOB_FORM, ...paramImport.initialValues, status: 'draft' }
    }
    return undefined
  })

  async function onDetailsSubmit(payload) {
    setSubmitting(true)
    try {
      const previousParsed = job?.parsed_jd ?? null
      const saved = job
        ? await updateJobRequest(job.id, payload)
        : await createJobRequest(
            isParamImport ? { ...payload, param_job_id: paramImport.paramJobId } : payload,
          )
      setJob((current) => current ?? saved)
      const full = await getJobRequest(saved.id)
      setJobData(full.id, full)
      setJob(full)
      setSkills((current) =>
        syncSkillsAfterReparse(current, previousParsed, full.parsed_jd),
      )
      setStep(2)
    } catch (err) {
      throw err instanceof ApiError ? err : new Error('Failed to parse job details')
    } finally {
      setSubmitting(false)
    }
  }

  async function onSkillsSubmit(nextSkills = skills) {
    if (!job?.id) return
    setSubmitting(true)
    setSkillsError(null)
    try {
      await updateJobRequest(job.id, { skills: nextSkills })
      // Step 1 cached this job without skills; opening it showed "0 must-have"
      // until a page refresh.
      await invalidateJob(job.id)
      toast.success('Job created')
      navigate('/org-admin/jobs', { replace: true })
    } catch (err) {
      setSkillsError(err instanceof ApiError ? err.message : 'Failed to save skills')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="max-w-3xl">
      <PageHeader
        breadcrumb={
          <p className="text-label-md text-secondary">
            <Link to="/org-admin/jobs" className="hover:underline">
              Jobs
            </Link>{' '}
            / {isClone ? 'Clone' : isParamImport ? 'Import from Param' : 'Create'}
          </p>
        }
        title={isClone ? 'Clone job' : isParamImport ? 'Import job from Param' : 'Create job'}
        description={
          isParamImport ? (
            <>
              Step 1 is prefilled from the Param job &ldquo;{paramImport.title}&rdquo;.
              <br />
              Review it, then continue to skills. Its Param applicants can be imported once
              the job is published.
            </>
          ) : isClone ? (
            <>
              Step 1 is prefilled from the source job.
              <br />
              Review the JD template, then continue to skills.
            </>
          ) : (
            <>
              Optional: upload a JD to prefill step 1.
              <br />
              Step 2 extracts skills and years so you can edit, add, or remove them.
            </>
          )
        }
      />
      <p className="text-label-md mb-md">
        <StepLabel n="1." label="Details" active={step === 1} />
        <span className="mx-sm text-outline-variant">/</span>
        <StepLabel n="2." label="Skills" active={step === 2} />
      </p>
      <Panel>
        {step === 1 ? (
          <JobForm
            key={detailsInitial ? (isParamImport ? 'param' : 'clone') : job?.id ?? 'new'}
            initialValues={
              job ? jobToFormValues(job) : detailsInitial ?? undefined
            }
            onSubmit={onDetailsSubmit}
            submitting={submitting}
            submitLabel="Continue"
            submittingLabel="Parsing skills…"
            forceDraftStatus
          />
        ) : (
          <JobSkillsEditor
            skills={skills}
            onChange={setSkills}
            onBack={() => setStep(1)}
            onSubmit={onSkillsSubmit}
            submitting={submitting}
            error={skillsError}
            submitLabel="Create job"
          />
        )}
      </Panel>
    </div>
  )
}
