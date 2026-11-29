export interface WorkflowInput {
  type: string
  required: boolean
  default: unknown
  auto: string | null
}

export interface Workflow {
  id: string
  name: string
  description: string
  category: string
  version: number
  active_version?: number
  enabled: boolean
  inputs: Record<string, WorkflowInput>
  outputs: Record<string, { node_id: string; output_type: string }[]>
}

export type JobStatus =
  | 'pending'
  | 'dispatching'
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'interrupted'

export const TERMINAL_STATUSES: JobStatus[] = ['completed', 'failed', 'interrupted']

// Jobs that have not yet reached ComfyUI (SceneForge's own queue). These can be
// removed; once submitted they can only be cancelled.
export const NOT_STARTED_STATUSES: JobStatus[] = ['pending', 'dispatching']

// Human-readable label for a status (pending/dispatching both read as "queued").
export function statusLabel(status: JobStatus): string {
  if (status === 'pending' || status === 'dispatching') return 'queued'
  return status
}

export interface JobOutput {
  id: number
  node_id: string
  comfyui_filename: string
  width: number | null
  height: number | null
  size_bytes: number | null
  thumbnail_url: string
  original_url: string
}

export interface Job {
  client_id: string
  comfyui_prompt_id: string | null
  workflow_id: string
  workflow_name: string
  workflow_version: number
  category: string
  status: JobStatus
  progress: number
  prompt: string | null
  error: string | null
  inputs: Record<string, unknown>
  batch_id: string | null
  batch_name: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  outputs: JobOutput[]
}

// --- Batch generation -------------------------------------------------------
// A batch is a group of ordinary jobs that share a batch_id (one per
// character/scene combination). See backend/app/services/batch.py.

export type BatchDirection = 'character_to_scenes' | 'scene_to_characters'
export type BatchSubject = 'male' | 'female' | 'unspecified'

// A (scene reference, character reference) pair — one resulting job. Used for
// the client-side preview / count; the server re-derives the same pairs from
// the selection it is sent (see utils/batchCombinations + backend batch.py).
export interface BatchCombination {
  scene_asset_file_id: number
  character_asset_file_id: number
}

// One side of a batch: an asset plus the exact reference file ids to include.
// The client sends every reference by default and lets the user narrow the set.
export interface BatchAssetSelection {
  asset_id: number
  ref_ids: number[]
}

export interface BatchSettings {
  composition_prompt: string
  universal_instructions: string
  subject: BatchSubject
  swap_mode: boolean
  steps: number
  seed: string | number
}

export interface BatchCreateRequest {
  workflow_id: string
  batch_name: string
  direction: BatchDirection
  settings: BatchSettings
  // The single shared asset (character for character_to_scenes, scene for
  // scene_to_characters) and its included references.
  single: BatchAssetSelection
  // The many-side assets, each with its included references.
  many: BatchAssetSelection[]
}

export interface BatchSummary {
  total: number
  completed: number
  running: number
  queued: number
  canceled: number
  failed: number
}

// Derived on the server from the jobs' actual states.
export type BatchStatus =
  | 'queued'
  | 'running'
  | 'canceling'
  | 'completed'
  | 'partially_completed'
  | 'canceled'
  | 'failed'

export interface Batch {
  batch_id: string
  name: string
  category: string
  workflow_id: string
  created_at: string
  status: BatchStatus
  summary: BatchSummary
  jobs: Job[]
}

// --- Generation History -----------------------------------------------------
// History is a read-only, filterable, paginated view over past jobs. The list
// returns lightweight `HistoryEntry` rows; the detail is the full `Job` plus
// the resolved source/character/scene references and the sampler/scheduler
// read from the pinned workflow template.

export const CATEGORY_LABEL: Record<string, string> = {
  general_generation: 'General Generation',
  image_modification: 'Image Modification',
  character_swap: 'Character Swap',
}

// A reference shown on a history card (available refs only).
export interface HistoryCardRef {
  role: 'source' | 'scene' | 'character'
  name: string
  thumbnail_url: string | null
}

export interface HistoryEntry {
  client_id: string
  category: string
  status: JobStatus
  prompt: string | null
  created_at: string
  workflow_name: string
  workflow_version: number
  batch_id: string | null
  batch_name: string | null
  output_count: number
  thumbnail_url: string | null
  references: HistoryCardRef[]
}

export interface HistoryPage {
  items: HistoryEntry[]
  // Matching count; null on incremental pages (offset > 0) where it is skipped.
  total: number | null
  limit: number
  offset: number
  has_more: boolean
}

// A resolved image reference on the detail view. A reference whose asset/file
// has since been deleted is present with available=false (never dropped).
export interface HistoryRef {
  role: 'source' | 'scene' | 'character'
  asset_file_id: number
  asset_name: string | null
  kind: string | null
  thumbnail_url: string | null
  original_url: string | null
  width: number | null
  height: number | null
  available: boolean
}

export type HistoryDetail = Job & {
  references: HistoryRef[]
  sampler: string | null
  scheduler: string | null
}
