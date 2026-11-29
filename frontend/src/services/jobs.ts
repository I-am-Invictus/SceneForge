import type { Batch, BatchCreateRequest, Job, Workflow } from '../types/jobs'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init)
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (body.detail) detail = String(body.detail)
    } catch {
      // keep default detail
    }
    throw new Error(detail)
  }
  return (await res.json()) as T
}

export function listWorkflows(): Promise<Workflow[]> {
  return request<Workflow[]>('/api/workflows')
}

export function generate(
  workflowId: string,
  inputs: Record<string, unknown>,
): Promise<Job> {
  return request<Job>(`/api/generate/${workflowId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inputs }),
  })
}

export function listJobs(
  params: {
    workflow_id?: string
    status?: string
    batch_id?: string
    limit?: number
  } = {},
): Promise<Job[]> {
  const search = new URLSearchParams()
  if (params.workflow_id) search.set('workflow_id', params.workflow_id)
  if (params.status) search.set('status', params.status)
  if (params.batch_id) search.set('batch_id', params.batch_id)
  if (params.limit != null) search.set('limit', String(params.limit))
  const qs = search.toString()
  return request<Job[]>(`/api/jobs${qs ? `?${qs}` : ''}`)
}

export function getJob(clientId: string): Promise<Job> {
  return request<Job>(`/api/jobs/${clientId}`)
}

export function cancelJob(clientId: string): Promise<Job> {
  return request<Job>(`/api/jobs/${clientId}/cancel`, { method: 'POST' })
}

export function removeJob(clientId: string): Promise<void> {
  return request<void>(`/api/jobs/${clientId}`, { method: 'DELETE' })
}

export function deleteJobOutput(
  clientId: string,
  outputId: number,
): Promise<Job> {
  return request<Job>(`/api/jobs/${clientId}/outputs/${outputId}`, {
    method: 'DELETE',
  })
}

export function moveJobOutput(
  clientId: string,
  outputId: number,
  folder: 'character' | 'scene',
): Promise<Job> {
  return request<Job>(`/api/jobs/${clientId}/outputs/${outputId}/move`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ folder }),
  })
}

export function addJobOutputToAsset(
  clientId: string,
  outputId: number,
  kind: 'character' | 'scene',
  assetId: number,
  makeDefault: boolean,
): Promise<Job> {
  return request<Job>(
    `/api/jobs/${clientId}/outputs/${outputId}/add-reference`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind, asset_id: assetId, make_default: makeDefault }),
    },
  )
}

export function createBatch(payload: BatchCreateRequest): Promise<Batch> {
  return request<Batch>('/api/batches', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

// How many batches the history (Batches tab) shows by default: the newest N
// created. The backend applies this limit in the DB query, not the client.
export const BATCH_HISTORY_LIMIT = 25

export function listBatches(limit = BATCH_HISTORY_LIMIT): Promise<Batch[]> {
  return request<Batch[]>(`/api/batches?limit=${limit}`)
}

export function getBatch(batchId: string): Promise<Batch> {
  return request<Batch>(`/api/batches/${batchId}`)
}

export function cancelBatch(batchId: string): Promise<Batch> {
  return request<Batch>(`/api/batches/${batchId}/cancel`, { method: 'POST' })
}

export function removeBatch(batchId: string): Promise<Batch> {
  return request<Batch>(`/api/batches/${batchId}`, { method: 'DELETE' })
}
