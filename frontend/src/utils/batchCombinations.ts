import type { Asset } from '../types/assets'
import type { BatchAssetSelection, BatchCombination } from '../types/jobs'

// Which references of each asset are included, keyed by asset id. An asset
// absent from the map defaults to "all of its references".
export type RefSelection = Record<number, number[]>

export function includedRefIds(
  asset: Asset,
  refSelection: RefSelection,
): number[] {
  const ids = refSelection[asset.id]
  if (ids === undefined) return asset.files.map((f) => f.id)
  const set = new Set(ids)
  // Preserve the asset's own file order so the combination order is stable.
  return asset.files.map((f) => f.id).filter((id) => set.has(id))
}

/**
 * Expand a batch selection into the exact list of (scene reference, character
 * reference) pairs that will become jobs. The single side's references are
 * crossed with every many-side asset's references.
 *
 * Order: many asset (outer), single reference, many reference — identical to
 * the server's expansion (backend/app/services/batch.py) so the preview and the
 * created jobs always match.
 */
export function buildCombinations(
  singleAsset: Asset,
  manyAssets: Asset[],
  singleIsCharacter: boolean,
  refSelection: RefSelection,
): BatchCombination[] {
  const singleRefs = includedRefIds(singleAsset, refSelection)
  const out: BatchCombination[] = []
  for (const asset of manyAssets) {
    const manyRefs = includedRefIds(asset, refSelection)
    for (const singleRef of singleRefs) {
      for (const manyRef of manyRefs) {
        out.push(
          singleIsCharacter
            ? { scene_asset_file_id: manyRef, character_asset_file_id: singleRef }
            : { scene_asset_file_id: singleRef, character_asset_file_id: manyRef },
        )
      }
    }
  }
  return out
}

// Per-many-asset job contribution, for the "Scene 1: 3 × 2 = 6 jobs" breakdown.
export function perAssetJobCounts(
  singleAsset: Asset,
  manyAssets: Asset[],
  refSelection: RefSelection,
): { asset: Asset; refCount: number; jobs: number }[] {
  const singleCount = includedRefIds(singleAsset, refSelection).length
  return manyAssets.map((asset) => {
    const refCount = includedRefIds(asset, refSelection).length
    return { asset, refCount, jobs: singleCount * refCount }
  })
}

// The selection to send for one asset (its id + the included reference ids).
export function toSelection(
  asset: Asset,
  refSelection: RefSelection,
): BatchAssetSelection {
  return { asset_id: asset.id, ref_ids: includedRefIds(asset, refSelection) }
}
