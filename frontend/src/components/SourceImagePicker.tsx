import { useEffect, useState } from 'react'
import { Dialog } from './Dialog'
import { listAssets } from '../services/assets'
import type { Asset, AssetFile, AssetKind } from '../types/assets'

interface SourceImagePickerProps {
  onClose: () => void
  onSelect: (asset: Asset, file: AssetFile) => void
  /** The library shown for selection: 'character' when picking a character,
   *  'scene' when picking a scene. */
  kind: AssetKind
  /** When true, clicking an asset card selects the whole asset immediately
   *  (no reference is chosen here); the parent decides which of the asset's
   *  references to use. Used by the batch page, where every reference is
   *  expanded across the batch. The returned ``file`` is just the default (or
   *  first) reference as a representative and can be ignored. */
  pickAssetOnly?: boolean
}

const KIND_LABEL: Record<AssetKind, { plural: string; noun: string }> = {
  character: { plural: 'Characters', noun: 'character' },
  scene: { plural: 'Scenes', noun: 'scene' },
}

/**
 * Read-only picker for choosing a source image (a character or scene) and one
 * of its reference files as an input for the current operation. Selecting an
 * image only feeds the workflow: it never changes the asset's default
 * reference, uploads, or otherwise modifies the library. Asset management
 * (upload, add / set-default / remove references) lives on the asset detail
 * page, so nothing here can accidentally mutate library data.
 */
export function SourceImagePicker({
  onClose,
  onSelect,
  kind,
  pickAssetOnly = false,
}: SourceImagePickerProps) {
  const [assets, setAssets] = useState<Asset[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<number | null>(null)

  function representativeFile(asset: Asset): AssetFile {
    return asset.files.find((f) => f.is_default) ?? asset.files[0]
  }

  const labels = KIND_LABEL[kind]

  useEffect(() => {
    let cancelled = false
    setAssets(null)
    setError(null)
    setExpanded(null)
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

  const expandedAsset = assets?.find((a) => a.id === expanded) ?? null

  const title = pickAssetOnly
    ? `Select the ${labels.noun}`
    : 'Select source image'

  return (
    <Dialog title={title} onClose={onClose} wide>
      {error && <p className="form-error">{error}</p>}
      {!assets && !error && (
        <div className="empty-note">Loading {labels.plural.toLowerCase()}…</div>
      )}
      {assets && assets.length === 0 && !error && (
        <div className="empty-note">
          No {labels.plural.toLowerCase()} yet — add one in the {labels.plural}{' '}
          library first.
        </div>
      )}
      {assets && assets.length > 0 && (
        <div className="picker-grid">
          {assets.map((asset) => (
            <button
              key={asset.id}
              type="button"
              className={`picker-card ${expanded === asset.id ? 'active' : ''}`}
              onClick={() => {
                if (pickAssetOnly) {
                  onSelect(asset, representativeFile(asset))
                } else {
                  setExpanded(expanded === asset.id ? null : asset.id)
                }
              }}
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
            </button>
          ))}
        </div>
      )}

      {expandedAsset && !pickAssetOnly && (
        <div className="picker-files">
          {expandedAsset.files.map((file) => (
            <div
              key={file.id}
              className="picker-file"
              role="button"
              tabIndex={0}
              onClick={() => onSelect(expandedAsset, file)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') onSelect(expandedAsset, file)
              }}
              title={file.display_name}
            >
              <img src={file.thumbnail_url} alt="" loading="lazy" />
              <span className="picker-file-meta">
                {file.width}×{file.height}
              </span>
              {file.is_default && (
                <span className="picker-file-default">Default</span>
              )}
            </div>
          ))}
        </div>
      )}
    </Dialog>
  )
}
