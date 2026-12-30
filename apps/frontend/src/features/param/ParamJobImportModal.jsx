import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { Alert } from '../../components/ui/Alert'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Input } from '../../components/ui/Input'
import { Modal } from '../../components/ui/Modal'
import { Spinner } from '../../components/ui/Spinner'
import { ApiError } from '../../lib/api/client'
import { listParamJobsRequest, prefillParamJobRequest } from '../jobs/api'
import { EMPTY_JOB_FORM, formatDate, importFormToValues } from '../jobs/jobFields'

function errorMessage(err, fallback) {
  return err instanceof ApiError ? err.message : fallback
}

/**
 * Pick an active Param job; its description prefills the Create Job form,
 * where HR reviews it and saves. The saved job stays linked to Param so its
 * applicants can be imported.
 */
export function ParamJobImportModal({ open, onClose }) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [importingId, setImportingId] = useState(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await listParamJobsRequest({ page, query: search }))
    } catch (err) {
      setError(errorMessage(err, 'Could not load jobs from Param'))
    } finally {
      setLoading(false)
    }
  }, [page, search])

  useEffect(() => {
    if (open) void load()
  }, [open, load])

  useEffect(() => {
    if (!open) {
      setImportingId(null)
    }
  }, [open])

  async function onImport(job) {
    setImportingId(job.id)
    try {
      const prefill = await prefillParamJobRequest(job.id)
      if (prefill.imported_job_id) {
        toast.message('This Param job is already in EZScreen')
        navigate(`/org-admin/jobs/${prefill.imported_job_id}`)
        return
      }
      navigate('/org-admin/jobs/new', {
        state: {
          paramImport: {
            paramJobId: prefill.param_job_id,
            title: prefill.title,
            initialValues: importFormToValues(prefill.form, EMPTY_JOB_FORM),
          },
        },
      })
    } catch (err) {
      toast.error(errorMessage(err, 'Could not import this job'))
      setImportingId(null)
    }
  }

  const items = data?.items ?? []
  const busy = Boolean(importingId)

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!busy) onClose()
      }}
      title="Import job from Param"
      className="max-w-3xl"
    >
      <p className="text-body-sm text-on-surface-variant mb-md">
        Active jobs from Param. Importing fills the Create Job form with the job
        description; review it and save.
      </p>

      <form
        className="flex gap-sm mb-md"
        onSubmit={(event) => {
          event.preventDefault()
          setPage(1)
          setSearch(query)
        }}
      >
        <div className="min-w-0 flex-1">
          <Input
            placeholder="Search by title or requisition number"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            disabled={busy}
          />
        </div>
        <Button type="submit" variant="secondary" icon="search" disabled={busy}>
          Search
        </Button>
      </form>

      {error ? <Alert>{error}</Alert> : null}

      {loading && !data ? (
        <div className="flex justify-center py-xl">
          <Spinner />
        </div>
      ) : null}

      {!loading && !error && data && items.length === 0 ? (
        <p className="py-lg text-center text-body-sm text-on-surface-variant">
          {search ? 'No Param jobs match this search.' : 'No active jobs in Param.'}
        </p>
      ) : null}

      {items.length > 0 ? (
        <ul className="divide-y divide-outline-variant/60 rounded-xl border border-outline-variant/70">
          {items.map((job) => (
            <li key={job.id} className="flex items-center gap-md px-md py-sm">
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium text-on-surface">{job.title}</p>
                <p className="text-label-md text-on-surface-variant">
                  {[
                    job.req_id ? `Req #${job.req_id}` : null,
                    job.location || (job.is_remote ? 'Remote' : null),
                    job.created_at ? `Created ${formatDate(job.created_at)}` : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
              </div>
              {job.imported_job_id ? (
                <div className="flex shrink-0 items-center gap-sm">
                  <Badge tone="success">Already imported</Badge>
                  <Link
                    to={`/org-admin/jobs/${job.imported_job_id}`}
                    className="text-label-md text-primary hover:underline"
                  >
                    Open
                  </Link>
                </div>
              ) : (
                <Button
                  size="sm"
                  icon="download"
                  className="shrink-0"
                  loading={importingId === job.id}
                  disabled={busy && importingId !== job.id}
                  onClick={() => void onImport(job)}
                >
                  {importingId === job.id ? 'Reading job…' : 'Import'}
                </Button>
              )}
            </li>
          ))}
        </ul>
      ) : null}

      {data && (page > 1 || data.has_next) ? (
        <div className="mt-md flex items-center justify-between">
          <Button
            variant="ghost"
            size="sm"
            icon="chevron_left"
            disabled={page <= 1 || loading || busy}
            onClick={() => setPage((value) => Math.max(1, value - 1))}
          >
            Previous
          </Button>
          <span className="text-label-md text-on-surface-variant">Page {page}</span>
          <Button
            variant="ghost"
            size="sm"
            disabled={!data.has_next || loading || busy}
            onClick={() => setPage((value) => value + 1)}
          >
            Next
          </Button>
        </div>
      ) : null}
    </Modal>
  )
}
