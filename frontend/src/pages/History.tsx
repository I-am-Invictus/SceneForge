import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { listAssets } from '../services/assets'
import { listBatches, listHistory, type HistoryQuery } from '../services/jobs'
import type { Asset } from '../types/assets'
import type { Batch, HistoryEntry, JobStatus } from '../types/jobs'
import { CATEGORY_LABEL, statusLabel } from '../types/jobs'
import { formatDateTime } from '../utils/dates'

const PAGE_SIZE = 30

const ROLE_LABEL: Record<string, string> = {
  source: 'Source',
  scene: 'Scene',
  character: 'Character',
}
const CATEGORY_OPTIONS = [
  'general_generation',
  'image_modification',
  'character_swap',
]
const STATUS_OPTIONS: JobStatus[] = [
  'completed',
  'running',
  'pending',
  'failed',
  'interrupted',
]

interface Filters {
  category: string
  status: string
  batch_id: string
  character_id: number | ''
  scene_id: number | ''
  source_id: number | ''
  q: string
  date_from: string
  date_to: string
}

const EMPTY: Filters = {
  category: '',
  status: '',
  batch_id: '',
  character_id: '',
  scene_id: '',
  source_id: '',
  q: '',
  date_from: '',
  date_to: '',
}

function Thumb({ url }: { url: string | null }) {
  const [failed, setFailed] = useState(false)
  if (!url || failed) {
    return (
      <div className="history-card-ph" aria-hidden="true">
        <span>◈</span>
      </div>
    )
  }
  return (
    <img src={url} alt="" loading="lazy" onError={() => setFailed(true)} />
  )
}

export function History() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  // The URL is the source of truth for the *initial* filters, so deep links
  // (e.g. a batch's "view all jobs" button) land pre-filtered.
  const [filters, setFilters] = useState<Filters>(() => ({
    ...EMPTY,
    category: searchParams.get('category') ?? '',
    status: searchParams.get('status') ?? '',
    batch_id: searchParams.get('batch_id') ?? '',
    character_id: searchParams.get('character_id')
      ? Number(searchParams.get('character_id'))
      : '',
    scene_id: searchParams.get('scene_id')
      ? Number(searchParams.get('scene_id'))
      : '',
    source_id: searchParams.get('source_id')
      ? Number(searchParams.get('source_id'))
      : '',
    q: searchParams.get('q') ?? '',
    date_from: searchParams.get('date_from') ?? '',
    date_to: searchParams.get('date_to') ?? '',
  }))
  const [search, setSearch] = useState(() => searchParams.get('q') ?? '')
  const [items, setItems] = useState<HistoryEntry[]>([])
  const [total, setTotal] = useState<number | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // filter option sources (loaded once)
  const [characters, setCharacters] = useState<Asset[]>([])
  const [scenes, setScenes] = useState<Asset[]>([])
  const [batches, setBatches] = useState<Batch[]>([])

  useEffect(() => {
    listAssets('character').then(setCharacters).catch(() => setCharacters([]))
    listAssets('scene').then(setScenes).catch(() => setScenes([]))
    listBatches().then(setBatches).catch(() => setBatches([]))
  }, [])

  // debounce the free-text search into the committed filters
  useEffect(() => {
    const id = window.setTimeout(() => {
      setFilters((f) => (f.q === search ? f : { ...f, q: search }))
    }, 300)
    return () => window.clearTimeout(id)
  }, [search])

  const buildQuery = useCallback(
    (offset: number): HistoryQuery => ({
      category: filters.category || undefined,
      status: filters.status || undefined,
      batch_id: filters.batch_id || undefined,
      character_id: filters.character_id === '' ? undefined : filters.character_id,
      scene_id: filters.scene_id === '' ? undefined : filters.scene_id,
      source_id: filters.source_id === '' ? undefined : filters.source_id,
      q: filters.q || undefined,
      date_from: filters.date_from || undefined,
      date_to: filters.date_to || undefined,
      limit: PAGE_SIZE,
      offset,
    }),
    [filters],
  )

  const load = useCallback(
    async (offset: number, append: boolean) => {
      if (append) setLoadingMore(true)
      else {
        setLoading(true)
        setError(null)
      }
      try {
        const page = await listHistory(buildQuery(offset))
        setItems((prev) => (append ? [...prev, ...page.items] : page.items))
        if (page.total != null) setTotal(page.total)
        setHasMore(page.has_more)
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setLoading(false)
        setLoadingMore(false)
      }
    },
    [buildQuery],
  )

  // reload from the start whenever the committed filters change
  useEffect(() => {
    void load(0, false)
  }, [load])

  const activeFilterCount = Object.values(filters).filter((v) => v !== '').length
  const clearFilters = () => {
    setSearch('')
    setFilters(EMPTY)
  }

  function set<K extends keyof Filters>(key: K, value: Filters[K]) {
    setFilters((f) => ({ ...f, [key]: value }))
  }

  return (
    <div className="page">
      <header className="page-header">
        <h1>Generation History</h1>
      </header>

      <div className="history-toolbar">
        <div className="history-search">
          <input
            className="search-input"
            type="search"
            placeholder="Search prompts, batches, workflows…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <label className="history-filter">
          <span>Type</span>
          <select value={filters.category} onChange={(e) => set('category', e.target.value)}>
            <option value="">All types</option>
            {CATEGORY_OPTIONS.map((c) => (
              <option key={c} value={c}>
                {CATEGORY_LABEL[c] ?? c}
              </option>
            ))}
          </select>
        </label>

        <label className="history-filter">
          <span>Status</span>
          <select value={filters.status} onChange={(e) => set('status', e.target.value)}>
            <option value="">All statuses</option>
            {STATUS_OPTIONS.map((s) => (
              <option key={s} value={s}>
                {statusLabel(s)}
              </option>
            ))}
          </select>
        </label>

        <label className="history-filter">
          <span>Character</span>
          <select
            value={String(filters.character_id)}
            onChange={(e) =>
              set('character_id', e.target.value === '' ? '' : Number(e.target.value))
            }
          >
            <option value="">All characters</option>
            {characters.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>

        <label className="history-filter">
          <span>Scene</span>
          <select
            value={String(filters.scene_id)}
            onChange={(e) =>
              set('scene_id', e.target.value === '' ? '' : Number(e.target.value))
            }
          >
            <option value="">All scenes</option>
            {scenes.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>

        <label className="history-filter">
          <span>Batch</span>
          <select value={filters.batch_id} onChange={(e) => set('batch_id', e.target.value)}>
            <option value="">All batches</option>
            {batches.map((b) => (
              <option key={b.batch_id} value={b.batch_id}>
                {b.name || b.batch_id}
              </option>
            ))}
          </select>
        </label>

        <label className="history-filter">
          <span>From</span>
          <input
            type="date"
            value={filters.date_from}
            onChange={(e) => set('date_from', e.target.value)}
          />
        </label>

        <label className="history-filter">
          <span>To</span>
          <input
            type="date"
            value={filters.date_to}
            onChange={(e) => set('date_to', e.target.value)}
          />
        </label>

        {activeFilterCount > 0 && (
          <button type="button" className="btn secondary small history-clear" onClick={clearFilters}>
            Clear filters
          </button>
        )}
      </div>

      {total != null && (
        <p className="history-count">
          {total} generation{total === 1 ? '' : 's'}
          {activeFilterCount > 0 ? ' matching filters' : ''}
        </p>
      )}

      {error && <p className="form-error">{error}</p>}

      {loading ? (
        <p className="empty-note">Loading…</p>
      ) : items.length === 0 ? (
        <div className="gen-empty">
          <div className="placeholder-glyph" aria-hidden="true">
            ◈
          </div>
          <p>
            {activeFilterCount > 0
              ? 'No generations match the current filters.'
              : 'No generations yet. Run a generation to see it here.'}
          </p>
        </div>
      ) : (
        <>
          <div className="history-grid">
            {items.map((e) => (
              <div
                key={e.client_id}
                className="history-card"
                role="button"
                tabIndex={0}
                onClick={() => navigate(`/history/${e.client_id}`)}
                onKeyDown={(ev) => {
                  if (ev.key === 'Enter') navigate(`/history/${e.client_id}`)
                }}
              >
                <div className="history-card-thumb">
                  <Thumb url={e.thumbnail_url} />
                </div>
                <div className="history-card-body">
                  <div className="history-card-top">
                    <span className={`history-cat history-cat--${e.category}`}>
                      {CATEGORY_LABEL[e.category] ?? e.category}
                    </span>
                    <span className={`job-state job-state--${e.status}`}>
                      {statusLabel(e.status)}
                    </span>
                  </div>
                  {e.prompt && (
                    <p className="history-card-prompt" title={e.prompt}>
                      {e.prompt}
                    </p>
                  )}
                  {e.references.length > 0 && (
                    <div className="history-card-refs">
                      {e.references.map((r) => (
                        <span key={r.role} className="chip" title={`${ROLE_LABEL[r.role]}: ${r.name}`}>
                          {ROLE_LABEL[r.role]}: {r.name}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="history-card-meta">
                    <span className="dim">{formatDateTime(e.created_at)}</span>
                    {e.output_count > 1 && (
                      <span className="chip">{e.output_count} outputs</span>
                    )}
                    {e.batch_name && (
                      <span className="chip" title={e.batch_id || undefined}>
                        {e.batch_name}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
          {hasMore && (
            <div className="history-more">
              <button className="btn secondary" onClick={() => void load(items.length, true)} disabled={loadingMore}>
                {loadingMore ? 'Loading…' : 'Load more'}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  )
}
