import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AddToGalleryDialog } from '../components/AddToGalleryDialog'
import { BatchAssetPicker } from '../components/BatchAssetPicker'
import { ConfirmDialog } from '../components/ConfirmDialog'
import type { CompareImage } from '../components/ImageComparison'
import { Icon } from '../components/icons'
import { JobResultViewer } from '../components/JobResultViewer'
import { MoveToLibraryDialog } from '../components/MoveToLibraryDialog'
import { SourceImagePicker } from '../components/SourceImagePicker'
import { useAddToGallery } from '../hooks/useAddToGallery'
import { useMoveToLibrary } from '../hooks/useMoveToLibrary'
import { listAssets } from '../services/assets'
import {
  cancelBatch,
  createBatch,
  deleteJobOutput,
  getBatch,
  listBatches,
  listWorkflows,
  removeBatch,
} from '../services/jobs'
import type {
  Asset,
  AssetFile,
} from '../types/assets'
import {
  statusLabel,
  type Batch,
  type BatchDirection,
  type BatchStatus,
  type BatchSubject,
  type Job,
  type Workflow,
} from '../types/jobs'
import { buildEffectivePrompt } from '../utils/batchPrompt'

interface SourceSelection {
  asset: Asset
  file: AssetFile
}

const POLL_INTERVAL_MS = 2500

const SUBJECTS: { value: BatchSubject; label: string }[] = [
  { value: 'male', label: 'Male' },
  { value: 'female', label: 'Female' },
  { value: 'unspecified', label: 'Unspecified' },
]

function refFor(asset: Asset, override?: number): AssetFile {
  const byId = asset.files.find((f) => f.id === override)
  return byId ?? asset.files.find((f) => f.is_default) ?? asset.files[0]
}

export function Batches() {
  const [workflows, setWorkflows] = useState<Workflow[] | null>(null)

  // --- creation config ---
  const [direction, setDirection] = useState<BatchDirection>('character_to_scenes')
  const [characterSel, setCharacterSel] = useState<SourceSelection | null>(null)
  const [sceneSel, setSceneSel] = useState<SourceSelection | null>(null)
  const [sceneAssets, setSceneAssets] = useState<Asset[]>([])
  const [characterAssets, setCharacterAssets] = useState<Asset[]>([])
  const [refOverrides, setRefOverrides] = useState<Record<number, number>>({})
  const [pickerTarget, setPickerTarget] = useState<
    'single' | 'many' | null
  >(null)

  const [batchName, setBatchName] = useState('')
  const [compositionPrompt, setCompositionPrompt] = useState('')
  const [universalInstructions, setUniversalInstructions] = useState('')
  const [subject, setSubject] = useState<BatchSubject>('unspecified')
  const [swapMode, setSwapMode] = useState(true)
  const [stepsText, setStepsText] = useState('25')
  const [randomSeed, setRandomSeed] = useState(true)
  const [seedText, setSeedText] = useState('')

  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [justCreated, setJustCreated] = useState<{ name: string; count: number } | null>(null)

  // --- tracking ---
  const [batches, setBatches] = useState<Batch[]>([])
  const [expanded, setExpanded] = useState<{ batchId: string; jobs: Job[] } | null>(null)
  const [selectedClientId, setSelectedClientId] = useState<string | null>(null)
  const [sourceFiles, setSourceFiles] = useState<Map<number, AssetFile>>(new Map())
  const [confirmCancel, setConfirmCancel] = useState<string | null>(null)
  // Optimistic "cancellation in progress" for the batch we just asked to cancel;
  // cleared once polling shows the batch left the "canceling" state.
  const [cancelingId, setCancelingId] = useState<string | null>(null)
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<{
    clientId: string
    outputId: number
  } | null>(null)

  const workflow =
    workflows?.find((w) => w.category === 'character_swap' && w.enabled) ?? null

  const singleIsCharacter = direction === 'character_to_scenes'
  const singleSel = singleIsCharacter ? characterSel : sceneSel
  const manyAssets = singleIsCharacter ? sceneAssets : characterAssets
  const manyKind: 'scene' | 'character' = singleIsCharacter ? 'scene' : 'character'
  const singleKind: 'scene' | 'character' = singleIsCharacter ? 'character' : 'scene'

  const effectivePrompt = buildEffectivePrompt(
    compositionPrompt,
    universalInstructions,
    subject,
  )

  const upsertJob = useCallback((fresh: Job) => {
    setExpanded((prev) => {
      if (!prev || fresh.batch_id !== prev.batchId) return prev
      return {
        ...prev,
        jobs: [fresh, ...prev.jobs.filter((j) => j.client_id !== fresh.client_id)],
      }
    })
  }, [])
  const { moveTarget, requestMove, handleMove, handleAddToExisting, closeMove } =
    useMoveToLibrary(upsertJob)
  const { target: galleryTarget, requestAdd, closeAdd } = useAddToGallery()

  const refreshSourceFiles = useCallback(() => {
    Promise.all([listAssets('scene'), listAssets('character')])
      .then(([scenes, characters]) => {
        const map = new Map<number, AssetFile>()
        for (const a of [...scenes, ...characters])
          for (const f of a.files) map.set(f.id, f)
        setSourceFiles(map)
      })
      .catch(() => {
        // Comparison degrades to generated-only if assets can't be listed.
      })
  }, [])

  useEffect(() => {
    listWorkflows()
      .then(setWorkflows)
      .catch(() => setWorkflows([]))
    refreshSourceFiles()
  }, [refreshSourceFiles])

  const expandedBatchId = expanded?.batchId ?? null

  // Poll the batch list; also refresh the expanded batch's jobs. Keyed only on
  // which batch is expanded (a stable id) so a jobs update never re-triggers a
  // fetch loop.
  useEffect(() => {
    let stopped = false
    async function tick() {
      try {
        const list = await listBatches(50)
        if (!stopped) setBatches(list)
      } catch {
        // transient; the next tick retries
      }
      if (expandedBatchId) {
        try {
          const detail = await getBatch(expandedBatchId)
          if (!stopped) setExpanded({ batchId: detail.batch_id, jobs: detail.jobs })
        } catch {
          // transient
        }
      }
    }
    tick()
    const timer = setInterval(tick, POLL_INTERVAL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [expandedBatchId])

  // Drop the optimistic cancel flag once the batch leaves the "canceling" state.
  useEffect(() => {
    if (!cancelingId) return
    const b = batches.find((x) => x.batch_id === cancelingId)
    if (b && b.status !== 'canceling') setCancelingId(null)
  }, [batches, cancelingId])

  function toggleExpand(batchId: string) {
    setSelectedClientId(null)
    if (expanded?.batchId === batchId) setExpanded(null)
    else setExpanded({ batchId, jobs: [] })
  }

  function onManyConfirm(selected: Asset[]) {
    if (manyKind === 'scene') setSceneAssets(selected)
    else setCharacterAssets(selected)
    setPickerTarget(null)
  }

  function onSingleConfirm(asset: Asset, file: AssetFile) {
    if (singleKind === 'character') setCharacterSel({ asset, file })
    else setSceneSel({ asset, file })
    setPickerTarget(null)
  }

  function removeManyAsset(assetId: number) {
    if (manyKind === 'scene') setSceneAssets((prev) => prev.filter((a) => a.id !== assetId))
    else setCharacterAssets((prev) => prev.filter((a) => a.id !== assetId))
  }

  async function handleRunBatch() {
    if (!workflow || !singleSel || manyAssets.length === 0 || submitting) return
    setSubmitting(true)
    setFormError(null)
    setJustCreated(null)
    try {
      const steps = Number(stepsText)
      if (!Number.isFinite(steps) || steps < 1) {
        setFormError('Steps must be a positive number.')
        return
      }
      let seed: string | number = 'random'
      if (!randomSeed && seedText.trim() !== '') {
        const parsed = Number(seedText)
        if (!Number.isInteger(parsed)) {
          setFormError('Seed must be a whole number.')
          return
        }
        seed = parsed
      }
      const combinations = manyAssets.map((asset) => {
        const manyFile = refFor(asset, refOverrides[asset.id])
        return {
          scene_asset_file_id: singleIsCharacter ? manyFile.id : singleSel.file.id,
          character_asset_file_id: singleIsCharacter
            ? singleSel.file.id
            : manyFile.id,
        }
      })
      const created = await createBatch({
        workflow_id: workflow.id,
        batch_name: batchName.trim(),
        direction,
        settings: {
          composition_prompt: compositionPrompt.trim(),
          universal_instructions: universalInstructions.trim(),
          subject,
          swap_mode: swapMode,
          steps,
          seed,
        },
        combinations,
      })
      setJustCreated({ name: created.name, count: created.summary.total })
      setExpanded({ batchId: created.batch_id, jobs: created.jobs })
      // refresh the batch list immediately
      setBatches((prev) => [
        { ...created },
        ...prev.filter((b) => b.batch_id !== created.batch_id),
      ])
    } catch (e) {
      setFormError((e as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  async function handleCancelBatch() {
    if (!confirmCancel) return
    const id = confirmCancel
    setConfirmCancel(null)
    setCancelingId(id)
    // Keep the card expanded so the live status updates are visible as jobs
    // transition; polling refreshes the batch list + expanded jobs.
    try {
      await cancelBatch(id)
    } catch (e) {
      setFormError((e as Error).message)
      setCancelingId(null)
    }
  }

  async function handleRemoveBatch() {
    if (!confirmRemove) return
    const id = confirmRemove
    setConfirmRemove(null)
    await removeBatch(id)
    if (expanded?.batchId === id) setExpanded(null)
  }

  async function handleDeleteConfirmed() {
    if (!confirmDelete) return
    const { clientId, outputId } = confirmDelete
    const fresh = await deleteJobOutput(clientId, outputId)
    upsertJob(fresh)
  }

  function originalFor(job: Job): CompareImage | null {
    const src = job.inputs.scene_image
    if (!src || typeof src !== 'object') return null
    const ref = src as { asset_file_id?: number }
    const file = sourceFiles.get(ref.asset_file_id ?? -1)
    if (!file) return null
    return {
      src: file.original_url,
      width: file.width,
      height: file.height,
      alt: file.display_name,
    }
  }

  function summaryChips(batch: Batch) {
    const s = batch.summary
    return (
      <span className="batch-summary">
        <span className="chip chip--completed">✓ {s.completed}</span>
        <span className="chip chip--running">▶ {s.running}</span>
        <span className="chip chip--queued">⏳ {s.queued}</span>
        <span className="chip chip--canceled">⊘ {s.canceled}</span>
        <span className="chip chip--failed">✗ {s.failed}</span>
        <span className="chip">/ {s.total}</span>
      </span>
    )
  }

  function batchStatusChip(status: BatchStatus) {
    switch (status) {
      case 'canceling':
        return <span className="chip chip--canceled">Canceling…</span>
      case 'canceled':
        return <span className="chip chip--canceled">Canceled</span>
      case 'partially_completed':
        return <span className="chip chip--partial">Partially completed</span>
      case 'completed':
        return <span className="chip chip--completed">Completed</span>
      case 'failed':
        return <span className="chip chip--failed">Failed</span>
      default:
        return null
    }
  }

  const selectedBatchJob =
    expanded?.jobs.find((j) => j.client_id === selectedClientId) ?? null
  const viewerCompleted = selectedBatchJob?.status === 'completed'

  const canSubmit =
    !!workflow && !!singleSel && manyAssets.length > 0 && !submitting

  return (
    <div className="page">
      <header className="page-header">
        <h1>Batch Generation</h1>
      </header>

      <div className="gen-layout">
        {/* ---------------- create ---------------- */}
        <section className="gen-form" aria-label="Batch configuration">
          <h2>Create a batch</h2>
          <p className="gen-form-sub">
            {workflow
              ? `${workflow.name} v${workflow.version}`
              : 'No character swap workflow is enabled'}
          </p>

          <div className="field">
            <span>Direction</span>
            <div className="preset-chips">
              <button
                type="button"
                className={`preset-chip ${singleIsCharacter ? 'active' : ''}`}
                onClick={() => setDirection('character_to_scenes')}
              >
                One character → many scenes
              </button>
              <button
                type="button"
                className={`preset-chip ${!singleIsCharacter ? 'active' : ''}`}
                onClick={() => setDirection('scene_to_characters')}
              >
                One scene → many characters
              </button>
            </div>
          </div>

          <div className="field">
            <span>{singleIsCharacter ? 'Character' : 'Scene'}</span>
            {singleSel ? (
              <div className="source-card">
                <img
                  className="source-card-img"
                  src={singleSel.file.original_url}
                  alt={singleSel.file.display_name}
                />
                <div className="source-card-info">
                  <span className="source-card-name">{singleSel.asset.name}</span>
                  <span className="source-card-meta">
                    {singleSel.file.width}×{singleSel.file.height}
                  </span>
                </div>
                <button
                  type="button"
                  className="btn secondary"
                  onClick={() => setPickerTarget('single')}
                >
                  Change
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="file-drop source-pick"
                onClick={() => setPickerTarget('single')}
              >
                <Icon name={singleKind === 'character' ? 'characters' : 'scenes'} size={16} />
                Choose {singleIsCharacter ? 'the character' : 'the scene'}
              </button>
            )}
          </div>

          <div className="field">
            <span>
              {manyKind === 'scene' ? 'Scenes' : 'Characters'}
              {manyAssets.length > 0 && ` (${manyAssets.length} selected)`}
            </span>
            <button
              type="button"
              className="file-drop source-pick"
              onClick={() => setPickerTarget('many')}
            >
              <Icon name={manyKind === 'scene' ? 'scenes' : 'characters'} size={16} />
              {manyAssets.length > 0
                ? `Selected ${manyAssets.length} — review below`
                : `Select ${manyKind === 'scene' ? 'scenes' : 'characters'}`}
            </button>
          </div>

          <label className="field">
            <span>Batch name (optional)</span>
            <input
              value={batchName}
              onChange={(e) => setBatchName(e.target.value)}
              placeholder="e.g. Alice across the park scenes"
            />
          </label>

          <label className="field">
            <span>Who to replace (base instruction)</span>
            <textarea
              className="form-textarea"
              value={compositionPrompt}
              onChange={(e) => setCompositionPrompt(e.target.value)}
              placeholder="e.g. the person in the center"
            />
          </label>
          <p className="mode-hint">
            One person per scene? Leave this blank. Several? Say where the
            subject stands or a distinguishing feature.
          </p>

          <label className="field">
            <span>Universal reference instructions</span>
            <textarea
              className="form-textarea"
              value={universalInstructions}
              onChange={(e) => setUniversalInstructions(e.target.value)}
              placeholder="e.g. The scene must contain exactly one person."
            />
          </label>
          <p className="mode-hint">
            Applied to every job in the batch, on top of the base instruction —
            it never replaces the character or scene references.
          </p>

          <div className="field">
            <span>Subject</span>
            <div className="preset-chips">
              {SUBJECTS.map((s) => (
                <button
                  key={s.value}
                  type="button"
                  className={`preset-chip ${subject === s.value ? 'active' : ''}`}
                  onClick={() => setSubject(s.value)}
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>

          <div className="field">
            <span>Effective instructions (every job)</span>
            <div className="batch-effective">
              {effectivePrompt || '(empty — the workflow default applies)'}
            </div>
          </div>

          <div className="field">
            <span>Swap mode</span>
            <div className="preset-chips">
              <button
                type="button"
                className={`preset-chip ${swapMode ? 'active' : ''}`}
                onClick={() => setSwapMode(true)}
              >
                Whole body
              </button>
              <button
                type="button"
                className={`preset-chip ${!swapMode ? 'active' : ''}`}
                onClick={() => setSwapMode(false)}
              >
                Head only
              </button>
            </div>
          </div>

          <details className="advanced">
            <summary>Advanced</summary>
            <div className="advanced-body">
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={randomSeed}
                  onChange={(e) => setRandomSeed(e.target.checked)}
                />
                Random seed
              </label>
              <label className={`field ${randomSeed ? 'field-disabled' : ''}`}>
                <span>Seed</span>
                <input
                  value={seedText}
                  inputMode="numeric"
                  disabled={randomSeed}
                  onChange={(e) => setSeedText(e.target.value)}
                  placeholder="random"
                />
              </label>
              <label className="field">
                <span>Steps</span>
                <input
                  value={stepsText}
                  inputMode="numeric"
                  onChange={(e) => setStepsText(e.target.value)}
                />
              </label>
            </div>
          </details>

          {singleSel && manyAssets.length > 0 && (
            <div className="field">
              <span>
                Review — {manyAssets.length} job
                {manyAssets.length === 1 ? '' : 's'} will be created
              </span>
              <div className="batch-review">
                {manyAssets.map((asset) => {
                  const manyFile = refFor(asset, refOverrides[asset.id])
                  const singleFile = singleSel.file
                  const leftIsCharacter = singleIsCharacter
                  return (
                    <div className="batch-review-row" key={asset.id}>
                      <div className="batch-review-pair">
                        <img
                          src={(leftIsCharacter ? singleFile : manyFile).thumbnail_url}
                          alt=""
                          title={leftIsCharacter ? singleSel.asset.name : asset.name}
                        />
                        <span className="batch-review-arrow">→</span>
                        <img
                          src={(leftIsCharacter ? manyFile : singleFile).thumbnail_url}
                          alt=""
                          title={leftIsCharacter ? asset.name : singleSel.asset.name}
                        />
                      </div>
                      <span className="batch-review-names">
                        {leftIsCharacter
                          ? `${singleSel.asset.name} → ${asset.name}`
                          : `${singleSel.asset.name} → ${asset.name}`}
                      </span>
                      {asset.files.length > 1 ? (
                        <select
                          className="batch-review-ref"
                          value={manyFile.id}
                          onChange={(e) =>
                            setRefOverrides((prev) => ({
                              ...prev,
                              [asset.id]: Number(e.target.value),
                            }))
                          }
                          title="Choose which reference to use"
                        >
                          {asset.files.map((f) => (
                            <option key={f.id} value={f.id}>
                              {f.display_name}
                              {f.is_default ? ' (default)' : ''}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="batch-review-ref-fixed">{manyFile.display_name}</span>
                      )}
                      <button
                        type="button"
                        className="icon-btn"
                        title="Remove this combination"
                        onClick={() => removeManyAsset(asset.id)}
                      >
                        ✕
                      </button>
                    </div>
                  )
                })}
              </div>
            </div>
          )}

          <button
            type="button"
            className="btn"
            disabled={!canSubmit}
            onClick={() => void handleRunBatch()}
          >
            {submitting
              ? 'Submitting…'
              : `Run batch (${manyAssets.length} job${manyAssets.length === 1 ? '' : 's'})`}
          </button>
          {!workflow && (
            <p className="form-error">
              Enable the character swap workflow in Workflow Management.
            </p>
          )}
          {formError && <p className="form-error">{formError}</p>}
        </section>

        {/* ---------------- track ---------------- */}
        <section aria-label="Batch tracking">
          {justCreated && (
            <div className="batch-confirm">
              <p>
                ✓ {justCreated.count} jobs submitted to the queue.{' '}
              </p>
              <Link to="/queue" className="btn secondary">
                Go to Queue
              </Link>
            </div>
          )}

          <h2 className="results-title">Batches</h2>
          {batches.length === 0 ? (
            <div className="gen-empty">
              <div className="placeholder-glyph">◈</div>
              <p>No batches yet — create one on the left.</p>
            </div>
          ) : (
            <div className="batch-list">
              {batches.map((batch) => (
                <div className="batch-card" key={batch.batch_id}>
                  <button
                    type="button"
                    className="batch-card-head"
                    onClick={() => toggleExpand(batch.batch_id)}
                  >
                    <span className="batch-card-name">{batch.name}</span>
                    {summaryChips(batch)}
                    {batchStatusChip(batch.status)}
                    <span className="batch-card-chevron">
                      {expanded?.batchId === batch.batch_id ? '−' : '+'}
                    </span>
                  </button>
                  {expanded?.batchId === batch.batch_id && (
                    <div className="batch-card-body">
                      {expanded.jobs.length === 0 ? (
                        <p className="queue-empty">Loading jobs…</p>
                      ) : (
                        expanded.jobs.map((job) => (
                          <div
                            key={job.client_id}
                            role="button"
                            tabIndex={0}
                            className={`batch-job-row ${
                              selectedClientId === job.client_id ? 'selected' : ''
                            }`}
                            onClick={() => setSelectedClientId(job.client_id)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') setSelectedClientId(job.client_id)
                            }}
                          >
                            <span className={`job-state job-state--${job.status}`}>
                              {statusLabel(job.status)}
                            </span>
                            <span className="batch-job-prompt">
                              {job.prompt || job.workflow_name}
                            </span>
                            {!['completed', 'failed', 'interrupted'].includes(job.status) && (
                              <div className="progress">
                                <div
                                  className="progress-bar"
                                  style={{ width: `${Math.round(job.progress * 100)}%` }}
                                />
                              </div>
                            )}
                          </div>
                        ))
                      )}
                      <div className="batch-card-actions">
                        <button
                          type="button"
                          className="btn secondary small"
                          disabled={
                            cancelingId === batch.batch_id ||
                            batch.status === 'canceling'
                          }
                          onClick={() => setConfirmCancel(batch.batch_id)}
                        >
                          {cancelingId === batch.batch_id ||
                          batch.status === 'canceling'
                            ? 'Canceling…'
                            : 'Cancel batch'}
                        </button>
                        <button
                          type="button"
                          className="btn secondary small"
                          onClick={() => setConfirmRemove(batch.batch_id)}
                        >
                          Remove pending
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {selectedBatchJob && (
            <div className="batch-viewer">
              <JobResultViewer
                job={selectedBatchJob}
                original={originalFor(selectedBatchJob)}
                onDeleteOutput={
                  viewerCompleted
                    ? (cid, oid) => setConfirmDelete({ clientId: cid, outputId: oid })
                    : undefined
                }
                onMoveOutput={viewerCompleted ? requestMove : undefined}
                onAddToGallery={viewerCompleted ? requestAdd : undefined}
              />
            </div>
          )}
        </section>
      </div>

      {/* pickers */}
      {pickerTarget === 'single' && (
        <SourceImagePicker
          onClose={() => setPickerTarget(null)}
          onSelect={onSingleConfirm}
          kind={singleKind}
        />
      )}
      {pickerTarget === 'many' && (
        <BatchAssetPicker
          kind={manyKind}
          title={`Select ${manyKind === 'scene' ? 'scenes' : 'characters'}`}
          selectedIds={new Set(manyAssets.map((a) => a.id))}
          onConfirm={onManyConfirm}
          onClose={() => setPickerTarget(null)}
        />
      )}

      {moveTarget && (
        <MoveToLibraryDialog
          onMove={handleMove}
          onAddToExisting={handleAddToExisting}
          onClose={closeMove}
        />
      )}

      {galleryTarget && (
        <AddToGalleryDialog outputId={galleryTarget.outputId} onClose={closeAdd} />
      )}

      {confirmCancel && (
        <ConfirmDialog
          title="Cancel this batch?"
          message="This cancels every job in the batch that hasn't finished: not-started jobs are stopped in place and in-flight jobs are interrupted in ComfyUI. Completed outputs are kept."
          confirmLabel="Cancel batch"
          onConfirm={handleCancelBatch}
          onClose={() => setConfirmCancel(null)}
        />
      )}

      {confirmRemove && (
        <ConfirmDialog
          title="Remove pending jobs from this batch?"
          message="This removes only the jobs that haven't started yet. In-flight and finished jobs — and all completed images — are left untouched."
          confirmLabel="Remove pending"
          onConfirm={handleRemoveBatch}
          onClose={() => setConfirmRemove(null)}
        />
      )}

      {confirmDelete && (
        <ConfirmDialog
          title="Delete generated image?"
          message="This permanently removes the selected generated image and its thumbnail. Other outputs and your source assets are not affected."
          onConfirm={handleDeleteConfirmed}
          onClose={() => setConfirmDelete(null)}
        />
      )}
    </div>
  )
}
