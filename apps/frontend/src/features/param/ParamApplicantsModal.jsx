import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Modal } from '../../components/ui/Modal'
import { Spinner } from '../../components/ui/Spinner'
import { ApiError } from '../../lib/api/client'
import { cn } from '../../lib/cn'
import {
  importParamApplicantsRequest,
  listParamApplicantsRequest,
  updateParamSettingsRequest,
} from '../jobs/api'
import { formatDate, formatDateTime } from '../jobs/jobFields'

const STATUS = {
  new: { label: 'New', tone: 'info' },
  imported: { label: 'Imported', tone: 'success' },
  importing: { label: 'Importing…', tone: 'warning' },
  failed: { label: 'Failed', tone: 'danger' },
  no_resume: { label: 'No resume', tone: 'neutral' },
}

const SELECTABLE = new Set(['new', 'failed'])

function errorMessage(err, fallback) {
  return err instanceof ApiError ? err.message : fallback
}

function experienceLabel(years) {
  if (years == null) return null
  return `${Number(years).toFixed(1).replace(/\.0$/, '')} yrs`
}

/**
 * Param applicants of a job imported from Param: import some or all of the
 * new ones now, and switch automatic import on or off.
 */
export function ParamApplicantsModal({ open, onClose, job, onImported, onSettingsChanged }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(() => new Set())
  const [importing, setImporting] = useState(false)
  const [savingAuto, setSavingAuto] = useState(false)

  const load = useCallback(async () => {
    if (!job?.id) return
    setLoading(true)
    setError(null)
    try {
      const result = await listParamApplicantsRequest(job.id)
      setData(result)
      setSelected((current) => {
        const allowed = new Set(
          result.applicants.filter((a) => SELECTABLE.has(a.status)).map((a) => a.candidate_id),
        )
        return new Set([...current].filter((id) => allowed.has(id)))
      })
    } catch (err) {
      setError(errorMessage(err, 'Could not load applicants from Param'))
    } finally {
      setLoading(false)
    }
  }, [job?.id])

  useEffect(() => {
    if (open) {
      setSelected(new Set())
      void load()
    }
  }, [open, load])

  const applicants = useMemo(() => data?.applicants ?? [], [data])
  const selectable = applicants.filter((a) => SELECTABLE.has(a.status))
  const newCount = applicants.filter((a) => a.status === 'new').length
  const importedCount = applicants.filter((a) => a.status === 'imported').length
  const canImport = data?.accepts_applications !== false
  const sync = data?.sync
  const allSelected = selectable.length > 0 && selectable.every((a) => selected.has(a.candidate_id))

  function toggle(candidateId) {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(candidateId)) next.delete(candidateId)
      else next.add(candidateId)
      return next
    })
  }

  function toggleAll() {
    setSelected(allSelected ? new Set() : new Set(selectable.map((a) => a.candidate_id)))
  }

  async function runImport(candidateIds) {
    setImporting(true)
    try {
      const result = await importParamApplicantsRequest(job.id, candidateIds)
      if (result.queued > 0) {
        toast.success(
          `Importing ${result.queued} applicant${result.queued === 1 ? '' : 's'} from Param`,
        )
        onImported?.({ queued: result.queued, batchId: result.batch_id })
        onClose()
      } else {
        toast.message('Nothing new to import')
        void load()
      }
    } catch (err) {
      toast.error(errorMessage(err, 'Import failed'))
    } finally {
      setImporting(false)
    }
  }

  async function toggleAuto() {
    if (!sync) return
    setSavingAuto(true)
    try {
      const updated = await updateParamSettingsRequest(job.id, { auto_import: !sync.auto_import })
      setData((current) =>
        current
          ? { ...current, sync: { ...current.sync, auto_import: updated.param_auto_import } }
          : current,
      )
      onSettingsChanged?.(updated)
      toast.success(
        updated.param_auto_import ? 'Automatic import turned on' : 'Automatic import turned off',
      )
    } catch (err) {
      toast.error(errorMessage(err, 'Could not change automatic import'))
    } finally {
      setSavingAuto(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!importing) onClose()
      }}
      title="Applicants from Param"
      className="max-w-4xl"
    >
      {sync ? (
        <div className="mb-md flex flex-col gap-sm rounded-xl border border-outline-variant/70 bg-surface-container-low/40 p-md sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <p className="font-medium text-on-surface">Automatic import</p>
            <p className="text-label-md text-on-surface-variant">
              {sync.auto_import
                ? 'New Param applicants are imported and scored automatically.'
                : 'Off. Applicants are imported only when you import them here.'}
              {sync.last_synced_at ? ` Last checked ${formatDateTime(sync.last_synced_at)}.` : ''}
            </p>
            {sync.last_error ? (
              <p className="text-label-md text-error mt-xs">Last check failed: {sync.last_error}</p>
            ) : null}
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={sync.auto_import}
            aria-label="Automatic import"
            disabled={savingAuto}
            onClick={() => void toggleAuto()}
            className={cn(
              'relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors',
              sync.auto_import ? 'bg-primary' : 'bg-surface-container-highest',
              savingAuto && 'opacity-60',
            )}
          >
            <span
              className={cn(
                'inline-block h-5 w-5 rounded-full bg-white shadow transition-transform',
                sync.auto_import ? 'translate-x-6' : 'translate-x-1',
              )}
            />
          </button>
        </div>
      ) : null}

      {!canImport ? (
        <Alert tone="info" className="mb-md">Publish this job to import its Param applicants.</Alert>
      ) : null}
      {error ? <Alert className="mb-md">{error}</Alert> : null}

      {loading && !data ? (
        <div className="flex justify-center py-xl">
          <Spinner />
        </div>
      ) : null}

      {data && applicants.length === 0 ? (
        <p className="py-lg text-center text-body-sm text-on-surface-variant">
          No applicants on this job in Param yet.
        </p>
      ) : null}

      {applicants.length > 0 ? (
        <>
          <div className="mb-sm flex items-center justify-between gap-md">
            <p className="text-label-md text-on-surface-variant">
              {applicants.length} in Param · {importedCount} imported · {newCount} new
            </p>
            <Button
              variant="ghost"
              size="sm"
              icon="refresh"
              disabled={loading || importing}
              onClick={() => void load()}
            >
              Refresh
            </Button>
          </div>
          <div className="overflow-hidden rounded-xl border border-outline-variant/70">
            <table className="w-full text-left text-body-sm">
              <thead className="bg-surface-container-low/60 text-label-md text-on-surface-variant">
                <tr>
                  <th className="w-10 px-md py-sm">
                    <input
                      type="checkbox"
                      aria-label="Select all new applicants"
                      checked={allSelected}
                      disabled={!canImport || selectable.length === 0 || importing}
                      onChange={toggleAll}
                    />
                  </th>
                  <th className="px-sm py-sm font-medium">Candidate</th>
                  <th className="px-sm py-sm font-medium">Experience</th>
                  <th className="px-sm py-sm font-medium">Applied</th>
                  <th className="px-sm py-sm font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant/60">
                {applicants.map((applicant) => {
                  const status = STATUS[applicant.status] ?? STATUS.new
                  const canSelect = canImport && SELECTABLE.has(applicant.status)
                  return (
                    <tr key={applicant.candidate_id} className="align-top">
                      <td className="px-md py-sm">
                        <input
                          type="checkbox"
                          aria-label={`Select ${applicant.name || applicant.email || 'applicant'}`}
                          checked={selected.has(applicant.candidate_id)}
                          disabled={!canSelect || importing}
                          onChange={() => toggle(applicant.candidate_id)}
                        />
                      </td>
                      <td className="px-sm py-sm">
                        <p className="font-medium text-on-surface">
                          {applicant.name || 'Unnamed applicant'}
                        </p>
                        {applicant.email ? (
                          <p className="text-label-md text-on-surface-variant">{applicant.email}</p>
                        ) : null}
                      </td>
                      <td className="px-sm py-sm text-on-surface-variant">
                        {experienceLabel(applicant.experience_years) ?? '—'}
                      </td>
                      <td className="px-sm py-sm text-on-surface-variant">
                        {formatDate(applicant.applied_at)}
                      </td>
                      <td className="px-sm py-sm">
                        <div className="flex flex-col items-start gap-xs">
                          <Badge tone={status.tone}>{status.label}</Badge>
                          {applicant.status === 'imported' && applicant.application_id ? (
                            <Link
                              to={`/org-admin/jobs/${job.id}/applicants/${applicant.application_id}`}
                              className="text-label-md text-primary hover:underline"
                            >
                              View
                            </Link>
                          ) : null}
                          {applicant.status === 'failed' && applicant.error ? (
                            <p className="max-w-[16rem] text-label-md text-error">{applicant.error}</p>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="mt-md flex flex-wrap justify-end gap-sm">
            <Button
              variant="secondary"
              icon="download"
              disabled={!canImport || selected.size === 0 || importing}
              loading={importing && selected.size > 0}
              onClick={() => void runImport([...selected])}
            >
              Import selected{selected.size ? ` (${selected.size})` : ''}
            </Button>
            <Button
              icon="group_add"
              disabled={!canImport || newCount === 0 || importing}
              loading={importing && selected.size === 0}
              onClick={() => void runImport(null)}
            >
              Import all new{newCount ? ` (${newCount})` : ''}
            </Button>
          </div>
        </>
      ) : null}
    </Modal>
  )
}
