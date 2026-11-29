import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import type { CompareImage } from '../components/ImageComparison'
import { ImageComparison } from '../components/ImageComparison'
import {
  HistoryImageViewer,
  type HistoryViewerImage,
} from '../components/HistoryImageViewer'
import { getHistoryDetail } from '../services/jobs'
import type { HistoryDetail, HistoryRef } from '../types/jobs'
import { CATEGORY_LABEL, statusLabel } from '../types/jobs'
import { formatDateTime } from '../utils/dates'

const ROLE_LABEL: Record<string, string> = {
  source: 'Source',
  scene: 'Scene',
  character: 'Character',
}

function Dash() {
  return <span className="dim">—</span>
}

function Value({ v }: { v: unknown }) {
  return v != null && v !== '' ? <>{String(v)}</> : <Dash />
}

export function HistoryDetail() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()

  const [job, setJob] = useState<HistoryDetail | null>(null)
  const [notFound, setNotFound] = useState(false)
  const [outputIndex, setOutputIndex] = useState(0)
  const [viewing, setViewing] = useState<number | null>(null)

  const load = useCallback(() => {
    if (!id) return
    setNotFound(false)
    getHistoryDetail(id)
      .then((d) => setJob(d))
      .catch(() => setNotFound(true))
  }, [id])

  useEffect(() => {
    load()
  }, [load])

  const original = useMemo<CompareImage | null>(() => {
    if (!job) return null
    const wanted =
      job.category === 'character_swap' ? 'scene' : 'source'
    const ref = job.references.find((r) => r.role === wanted)
    if (!ref || !ref.available || !ref.original_url) return null
    return {
      src: ref.original_url,
      width: ref.width ?? undefined,
      height: ref.height ?? undefined,
      alt: ref.asset_name ?? undefined,
    }
  }, [job])

  const viewerImages = useMemo<HistoryViewerImage[]>(() => {
    if (!job) return []
    const list: HistoryViewerImage[] = []
    for (const r of job.references) {
      if (!r.available || !r.original_url) continue
      list.push({
        key: `ref-${r.asset_file_id}`,
        src: r.original_url,
        label: `${ROLE_LABEL[r.role]}: ${r.asset_name ?? r.role}`,
        width: r.width ?? undefined,
        height: r.height ?? undefined,
        thumbnail: r.thumbnail_url ?? r.original_url,
        original: null,
      })
    }
    job.outputs.forEach((o, i) => {
      list.push({
        key: `out-${o.id}`,
        src: o.original_url,
        label: `Result ${i + 1}`,
        width: o.width ?? undefined,
        height: o.height ?? undefined,
        thumbnail: o.thumbnail_url,
        original,
      })
    })
    return list
  }, [job, original])

  const configRows = useMemo<[string, unknown][]>(() => {
    if (!job) return []
    const i = job.inputs
    const out0 = job.outputs[0]
    const resolution =
      i.width != null && i.height != null
        ? `${i.width} × ${i.height}`
        : out0 && out0.width && out0.height
          ? `${out0.width} × ${out0.height}`
          : null
    const rows: [string, unknown][] = [
      ['Seed', i.seed],
      ['Steps', i.steps],
      ['CFG', i.cfg],
    ]
    if (i.denoise != null) rows.push(['Denoise', i.denoise])
    if (i.batch_size != null) rows.push(['Batch size', i.batch_size])
    if (i.swap_mode != null) rows.push(['Swap mode', i.swap_mode ? 'on' : 'off'])
    if (resolution) rows.push(['Resolution', resolution])
    rows.push(['Sampler', job.sampler])
    rows.push(['Scheduler', job.scheduler])
    return rows
  }, [job])

  if (notFound) {
    return (
      <div className="page">
        <p className="empty-note">Generation not found.</p>
      </div>
    )
  }
  if (!job) {
    return (
      <div className="page">
        <p className="empty-note">Loading…</p>
      </div>
    )
  }

  const inputs = job.inputs
  const positivePrompt =
    job.prompt ??
    (inputs.prompt != null
      ? String(inputs.prompt)
      : inputs.composition_prompt != null
        ? String(inputs.composition_prompt)
        : inputs.instruction != null
          ? String(inputs.instruction)
          : null)
  const negativePrompt =
    inputs.negative_prompt != null && String(inputs.negative_prompt) !== ''
      ? String(inputs.negative_prompt)
      : null

  const output = job.outputs[outputIndex]
  function openRef(ref: HistoryRef) {
    const idx = viewerImages.findIndex(
      (v) => v.key === `ref-${ref.asset_file_id}`,
    )
    if (idx >= 0) setViewing(idx)
  }
  function openOutput(i: number) {
    const idx = viewerImages.findIndex(
      (v) => v.key === `out-${job!.outputs[i].id}`,
    )
    if (idx >= 0) setViewing(idx)
  }

  return (
    <div className="page">
      <header className="page-header detail-header">
        <button className="btn secondary back-btn" onClick={() => navigate('/history')}>
          ← Generation History
        </button>
        <div className="detail-title-wrap">
          <h1>
            {job.workflow_name} <span className="dim">v{job.workflow_version}</span>
          </h1>
        </div>
        <span className={`job-state job-state--${job.status}`}>
          {statusLabel(job.status)}
        </span>
      </header>

      <div className="history-detail-layout">
        <div className="history-detail-main">
          <section className="history-section">
            <h2 className="history-section-title">Result</h2>
            {job.outputs.length === 0 ? (
              job.status === 'failed' || job.status === 'interrupted' ? (
                <div className="history-error-box">
                  {job.error || 'This job ended without producing an image.'}
                </div>
              ) : (
                <p className="empty-note">
                  No image yet — this job has not completed.
                </p>
              )
            ) : (
              <>
                <ImageComparison
                  original={original}
                  generated={{
                    src: output.original_url,
                    alt: output.comfyui_filename,
                    width: output.width ?? undefined,
                    height: output.height ?? undefined,
                  }}
                  resultKey={`${job.client_id}:${outputIndex}`}
                  onPrev={
                    job.outputs.length > 1
                      ? () => setOutputIndex((i) => Math.max(0, i - 1))
                      : undefined
                  }
                  onNext={
                    job.outputs.length > 1
                      ? () =>
                          setOutputIndex((i) => Math.min(job.outputs.length - 1, i + 1))
                      : undefined
                  }
                  canPrev={outputIndex > 0}
                  canNext={outputIndex < job.outputs.length - 1}
                />
                {job.outputs.length > 1 && (
                  <div className="history-output-picker">
                    {job.outputs.map((o, i) => (
                      <button
                        key={o.id}
                        type="button"
                        className={`output-thumb ${i === outputIndex ? 'active' : ''}`}
                        onClick={() => setOutputIndex(i)}
                        aria-label={`Show result ${i + 1}`}
                      >
                        <img src={o.thumbnail_url} alt="" loading="lazy" />
                      </button>
                    ))}
                  </div>
                )}
                <div className="history-result-actions">
                  <span className="dim">
                    Result {outputIndex + 1} of {job.outputs.length}
                  </span>
                  <button
                    className="btn secondary small"
                    onClick={() => openOutput(outputIndex)}
                  >
                    Open full view
                  </button>
                </div>
              </>
            )}
          </section>

          {job.references.length > 0 && (
            <section className="history-section">
              <h2 className="history-section-title">References used</h2>
              <div className="history-refs-row">
                {job.references.map((r) =>
                  r.available && r.thumbnail_url ? (
                    <button
                      key={r.role}
                      type="button"
                      className="history-ref-card"
                      onClick={() => openRef(r)}
                      title={`${ROLE_LABEL[r.role]}: ${r.asset_name ?? r.role}`}
                    >
                      <img src={r.thumbnail_url} alt="" loading="lazy" />
                      <span className="history-ref-label">
                        {ROLE_LABEL[r.role]}
                        {r.asset_name ? ` · ${r.asset_name}` : ''}
                      </span>
                    </button>
                  ) : (
                    <div
                      key={r.role}
                      className="history-ref-card history-ref-card--missing"
                    >
                      <div className="history-ref-ph">◈</div>
                      <span className="history-ref-label">
                        {ROLE_LABEL[r.role]}
                        {r.asset_name ? ` · ${r.asset_name}` : ''}
                      </span>
                      <span className="dim">no longer available</span>
                    </div>
                  ),
                )}
              </div>
            </section>
          )}
        </div>

        <aside className="history-detail-side">
          <section className="history-section">
            <h2 className="history-section-title">Generation configuration</h2>
            {positivePrompt && (
              <div className="history-prompt-box" title={positivePrompt}>
                <span className="history-prompt-cap">Prompt</span>
                {positivePrompt}
              </div>
            )}
            {negativePrompt && (
              <div className="history-prompt-box history-prompt-box--neg" title={negativePrompt}>
                <span className="history-prompt-cap">Negative prompt</span>
                {negativePrompt}
              </div>
            )}
            <dl className="history-dl">
              {configRows.map(([k, v]) => (
                <div className="history-dl-row" key={k}>
                  <dt>{k}</dt>
                  <dd>
                    <Value v={v} />
                  </dd>
                </div>
              ))}
            </dl>
          </section>

          <section className="history-section">
            <h2 className="history-section-title">Workflow</h2>
            <dl className="history-dl">
              <div className="history-dl-row">
                <dt>Name</dt>
                <dd>{job.workflow_name}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Version</dt>
                <dd>v{job.workflow_version}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Type</dt>
                <dd>{CATEGORY_LABEL[job.category] ?? job.category}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Identifier</dt>
                <dd className="mono">{job.workflow_id}</dd>
              </div>
            </dl>
          </section>

          <section className="history-section">
            <h2 className="history-section-title">Execution</h2>
            <dl className="history-dl">
              <div className="history-dl-row">
                <dt>Job ID</dt>
                <dd className="mono">{job.client_id}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Submitted</dt>
                <dd>{formatDateTime(job.created_at) || <Dash />}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Started</dt>
                <dd>{formatDateTime(job.started_at) || <Dash />}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Completed</dt>
                <dd>{formatDateTime(job.finished_at) || <Dash />}</dd>
              </div>
              <div className="history-dl-row">
                <dt>Status</dt>
                <dd>{statusLabel(job.status)}</dd>
              </div>
            </dl>
            {job.error && (
              <div className="history-error-box">{job.error}</div>
            )}
            {job.batch_id && (
              <button
                className="btn secondary small"
                onClick={() =>
                  navigate(`/history?batch_id=${encodeURIComponent(job.batch_id!)}`)
                }
              >
                View all jobs in {job.batch_name || 'this batch'}
              </button>
            )}
          </section>
        </aside>
      </div>

      {viewing !== null && viewerImages.length > 0 && (
        <HistoryImageViewer
          images={viewerImages}
          index={Math.min(viewing, viewerImages.length - 1)}
          onIndex={setViewing}
          onClose={() => setViewing(null)}
        />
      )}
    </div>
  )
}
