import { useMemo } from 'react'
import type { Asset, AssetFile } from '../types/assets'
import {
  buildCombinations,
  includedRefIds,
  perAssetJobCounts,
  type RefSelection,
} from '../utils/batchCombinations'

interface BatchReferencePlanProps {
  singleAsset: Asset
  manyAssets: Asset[]
  singleIsCharacter: boolean
  refSelection: RefSelection
  onToggleRef: (assetId: number, fileId: number) => void
  onSetAllRefs: (asset: Asset, on: boolean) => void
  onRemoveManyAsset: (assetId: number) => void
}

// Soft, non-blocking warning threshold. The server enforces a hard cap (see
// SCENEFORGE_MAX_BATCH_JOBS); this just nudges the user before a big batch.
const LARGE_BATCH_WARNING = 40
// Cap the rendered combination preview so a huge batch doesn't dump thousands
// of rows; the count is still exact.
const PREVIEW_CAP = 30

function RefThumb({
  file,
  on,
  onToggle,
}: {
  file: AssetFile
  on: boolean
  onToggle: () => void
}) {
  return (
    <button
      type="button"
      className={`plan-ref ${on ? 'plan-ref--on' : 'plan-ref--off'}`}
      onClick={onToggle}
      title={on ? `Exclude ${file.display_name}` : `Include ${file.display_name}`}
    >
      <img className="plan-ref-img" src={file.thumbnail_url} alt="" loading="lazy" />
      <span className="plan-ref-check">{on ? '✓' : ''}</span>
      {file.is_default && <span className="plan-ref-default">Default</span>}
    </button>
  )
}

function RefGroup({
  label,
  name,
  asset,
  meta,
  refSelection,
  onToggleRef,
  onSetAllRefs,
  trailing,
}: {
  label: string
  name: string
  asset: Asset
  meta: string
  refSelection: RefSelection
  onToggleRef: (assetId: number, fileId: number) => void
  onSetAllRefs: (asset: Asset, on: boolean) => void
  trailing?: React.ReactNode
}) {
  const included = new Set(includedRefIds(asset, refSelection))
  const noneSelected = included.size === 0
  return (
    <div className={`plan-group ${noneSelected ? 'plan-group--empty' : ''}`}>
      <div className="plan-group-head">
        <span className="plan-group-label">{label}</span>
        <span className="plan-group-name">{name}</span>
        <span className="plan-group-meta">{meta}</span>
        <span className="plan-group-controls">
          <button type="button" className="link-btn" onClick={() => onSetAllRefs(asset, true)}>
            All
          </button>
          <span className="plan-sep">/</span>
          <button type="button" className="link-btn" onClick={() => onSetAllRefs(asset, false)}>
            None
          </button>
          {trailing}
        </span>
      </div>
      {noneSelected && (
        <p className="plan-group-empty">No references included — this asset contributes 0 jobs.</p>
      )}
      <div className="plan-refs">
        {asset.files.map((file) => (
          <RefThumb
            key={file.id}
            file={file}
            on={included.has(file.id)}
            onToggle={() => onToggleRef(asset.id, file.id)}
          />
        ))}
      </div>
    </div>
  )
}

export function BatchReferencePlan({
  singleAsset,
  manyAssets,
  singleIsCharacter,
  refSelection,
  onToggleRef,
  onSetAllRefs,
  onRemoveManyAsset,
}: BatchReferencePlanProps) {
  const combinations = useMemo(
    () => buildCombinations(singleAsset, manyAssets, singleIsCharacter, refSelection),
    [singleAsset, manyAssets, singleIsCharacter, refSelection],
  )
  const perAsset = useMemo(
    () => perAssetJobCounts(singleAsset, manyAssets, refSelection),
    [singleAsset, manyAssets, refSelection],
  )
  const jobCount = combinations.length

  const fileById = useMemo(() => {
    const map = new Map<number, AssetFile>()
    for (const a of [singleAsset, ...manyAssets]) for (const f of a.files) map.set(f.id, f)
    return map
  }, [singleAsset, manyAssets])

  const singleLabel = singleIsCharacter ? 'Character' : 'Scene'
  const manyLabel = singleIsCharacter ? 'Scene' : 'Character'
  const singleRefCount = includedRefIds(singleAsset, refSelection).length

  const emptyAssets = [
    ...(singleRefCount === 0 ? [`${singleLabel} “${singleAsset.name}”`] : []),
    ...manyAssets
      .filter((a) => includedRefIds(a, refSelection).length === 0)
      .map((a) => `${manyLabel} “${a.name}”`),
  ]

  const previewRows = combinations.slice(0, PREVIEW_CAP)
  const previewHidden = combinations.length - previewRows.length

  return (
    <div className="batch-plan">
      <div className="batch-plan-head">
        <span className="batch-plan-count">
          {jobCount} job{jobCount === 1 ? '' : 's'}
        </span>
        <span className="batch-plan-formula">
          {singleRefCount} {singleLabel.toLowerCase()} ref
          {singleRefCount === 1 ? '' : 's'} across {manyAssets.length}{' '}
          {manyLabel.toLowerCase()}
          {manyAssets.length === 1 ? '' : 's'}
        </span>
      </div>

      {jobCount === 0 && (
        <p className="batch-plan-warn batch-plan-warn--error">
          No references are selected, so this batch would create no jobs.
        </p>
      )}
      {emptyAssets.map((label) => (
        <p key={label} className="batch-plan-warn">
          {label} has no reference images included, so it contributes no jobs.
        </p>
      ))}
      {jobCount > LARGE_BATCH_WARNING && (
        <p className="batch-plan-warn">
          Large batch: {jobCount} jobs. Each runs a full generation — consider
          narrowing the references if this is more than you expect.
        </p>
      )}

      <RefGroup
        label={singleLabel}
        name={singleAsset.name}
        asset={singleAsset}
        meta={`${includedRefIds(singleAsset, refSelection).length} included`}
        refSelection={refSelection}
        onToggleRef={onToggleRef}
        onSetAllRefs={onSetAllRefs}
      />
      {perAsset.map(({ asset, refCount, jobs }) => (
        <RefGroup
          key={asset.id}
          label={manyLabel}
          name={asset.name}
          asset={asset}
          meta={`${refCount} ref${refCount === 1 ? '' : 's'} → ${jobs} job${jobs === 1 ? '' : 's'}`}
          refSelection={refSelection}
          onToggleRef={onToggleRef}
          onSetAllRefs={onSetAllRefs}
          trailing={
            <button
              type="button"
              className="link-btn link-btn--danger"
              onClick={() => onRemoveManyAsset(asset.id)}
              title="Remove this asset from the batch"
            >
              Remove
            </button>
          }
        />
      ))}

      <details className="plan-preview">
        <summary>Preview the {jobCount} combinations</summary>
        {jobCount === 0 ? (
          <p className="plan-preview-empty">Nothing to preview yet.</p>
        ) : (
          <ul className="plan-preview-list">
            {previewRows.map((combo, i) => {
              const scene = fileById.get(combo.scene_asset_file_id)
              const character = fileById.get(combo.character_asset_file_id)
              return (
                <li key={i} className="plan-preview-row">
                  <img src={scene?.thumbnail_url} alt="" loading="lazy" />
                  <span className="batch-review-arrow">→</span>
                  <img src={character?.thumbnail_url} alt="" loading="lazy" />
                  <span className="plan-preview-names">
                    {scene?.display_name ?? '?'} → {character?.display_name ?? '?'}
                  </span>
                </li>
              )
            })}
            {previewHidden > 0 && (
              <li className="plan-preview-more">…and {previewHidden} more</li>
            )}
          </ul>
        )}
      </details>
    </div>
  )
}
