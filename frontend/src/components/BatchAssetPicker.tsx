import { useEffect, useState } from 'react'
import { Dialog } from './Dialog'
import { listAssets } from '../services/assets'
import type { Asset, AssetKind } from '../types/assets'

interface BatchAssetPickerProps {
  kind: AssetKind
  title: string
  selectedIds: Set<number>
  onConfirm: (selected: Asset[]) => void
  onClose: () => void
}

const KIND_LABEL: Record<AssetKind, string> = {
  character: 'character',
  scene: 'scene',
}

/**
 * Multi-select a set of assets (characters or scenes) for the "many" side of a
 * batch. The single shared asset is picked with SourceImagePicker instead, which
 * also lets you choose a specific reference. The picker returns the full Asset
 * objects (with their reference files) so the parent can build combinations
 * without a second fetch.
 */
export function BatchAssetPicker({
  kind,
  title,
  selectedIds,
  onConfirm,
  onClose,
}: BatchAssetPickerProps) {
  const [assets, setAssets] = useState<Asset[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Set<number>>(new Set(selectedIds))

  useEffect(() => {
    let cancelled = false
    listAssets(kind)
      .then((list) => {
        if (!cancelled) setAssets(list)
      })
      .catch((e) => {
        if (!cancelled) setError((e as Error).message)
      })
    return () => {
      cancelled = true
    }
  }, [kind])

  function toggle(id: number) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const label = KIND_LABEL[kind]

  return (
    <Dialog title={title} onClose={onClose} wide>
      {error && <p className="form-error">{error}</p>}
      {!assets && !error && (
        <div className="empty-note">Loading {label}s…</div>
      )}
      {assets && assets.length === 0 && !error && (
        <div className="empty-note">
          No {label}s yet — add some in the {label} library first.
        </div>
      )}
      {assets && assets.length > 0 && (
        <>
          <div className="batch-pick-toolbar">
            <button
              type="button"
              className="btn secondary small"
              onClick={() => setSelected(new Set(assets.map((a) => a.id)))}
            >
              Select all
            </button>
            <button
              type="button"
              className="btn secondary small"
              onClick={() => setSelected(new Set())}
            >
              Clear
            </button>
          </div>
          <div className="batch-pick-grid">
            {assets.map((asset) => (
              <button
                key={asset.id}
                type="button"
                className={`picker-card ${selected.has(asset.id) ? 'active' : ''}`}
                onClick={() => toggle(asset.id)}
              >
                <div className="picker-card-thumb">
                  {asset.thumbnail_url && (
                    <img src={asset.thumbnail_url} alt="" loading="lazy" />
                  )}
                </div>
                <span className="picker-card-name">{asset.name}</span>
                <span className="picker-card-meta">
                  {asset.files.length} image{asset.files.length === 1 ? '' : 's'}
                </span>
                {selected.has(asset.id) && (
                  <span className="batch-pick-check">✓</span>
                )}
              </button>
            ))}
          </div>
        </>
      )}
      <div className="dialog-actions">
        <button type="button" className="btn secondary" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => {
            if (assets) onConfirm(assets.filter((a) => selected.has(a.id)))
          }}
          disabled={!assets || selected.size === 0}
        >
          Choose {selected.size} {label}
          {selected.size === 1 ? '' : 's'}
        </button>
      </div>
    </Dialog>
  )
}
