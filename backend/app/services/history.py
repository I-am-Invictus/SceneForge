"""Generation History: server-side, filterable, paginated reads over past jobs.

Every generation is a row in the ``jobs`` table, so history is a query over
that table (plus a join-back to ``job_outputs`` for thumbnails and to
``asset_files`` for the source / character / scene references a job used).
History is strictly read-only: it never deletes or caps records, only pages and
filters them.

Per-generation parameters live in ``jobs.inputs_json`` (a JSON object keyed by
workflow input names); image inputs are recorded as ``{"asset_file_id": <id>}``.
Sampler/scheduler are not stored per job — they are part of the pinned workflow
template, read from disk here (accurately, never fabricated).
"""
import json
from datetime import date, datetime, time, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Asset, AssetFile, Job
from app.schemas.jobs import HistoryCardRef, HistoryEntry, HistoryRef
from app.services.images import media_token

DEFAULT_PAGE = 30
MAX_PAGE = 100

# image-reference input keys by the role they play, in detail-view order.
REFERENCE_ROLES = (
    ("source_image", "source"),
    ("scene_image", "scene"),
    ("character_1", "character"),
)


def _clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


def _loads(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def _day_end(day: date) -> datetime:
    # Inclusive of the whole picked day (up to 23:59:59.999999 UTC).
    return datetime.combine(day, time.max, tzinfo=timezone.utc)


def _filter_clauses(
    *,
    category: str | None,
    status: str | None,
    batch_id: str | None,
    character_id: int | None,
    scene_id: int | None,
    source_id: int | None,
    q: str | None,
    date_from: date | None,
    date_to: date | None,
):
    """Combinable WHERE clauses (AND) for the given filters. All of them are
    evaluated in the database, never client-side."""
    clauses = []
    if category:
        clauses.append(Job.category == category)
    if status:
        clauses.append(Job.status == status)
    if batch_id:
        clauses.append(Job.batch_id == batch_id)

    def by_asset(asset_id: int, keys: tuple[str, ...]):
        # A job "uses" the asset when any of its reference file ids appears in
        # the recorded image inputs. JSON1 extracts the nested asset_file_id.
        ids = select(AssetFile.id).where(AssetFile.asset_id == asset_id)
        return or_(
            *[
                func.json_extract(Job.inputs_json, f"$.{key}.asset_file_id").in_(ids)
                for key in keys
            ]
        )

    if character_id is not None:
        clauses.append(by_asset(character_id, ("character_1",)))
    if scene_id is not None:
        clauses.append(by_asset(scene_id, ("scene_image",)))
    if source_id is not None:
        clauses.append(by_asset(source_id, ("source_image",)))

    if q:
        like = f"%{q.strip()}%"
        clauses.append(
            or_(
                Job.prompt.ilike(like),
                Job.batch_name.ilike(like),
                Job.workflow_name.ilike(like),
                Job.inputs_json.ilike(like),
            )
        )
    if date_from is not None:
        clauses.append(Job.created_at >= _day_start(date_from))
    if date_to is not None:
        clauses.append(Job.created_at <= _day_end(date_to))
    return clauses


def list_history(
    db: Session,
    *,
    category: str | None = None,
    status: str | None = None,
    batch_id: str | None = None,
    character_id: int | None = None,
    scene_id: int | None = None,
    source_id: int | None = None,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = DEFAULT_PAGE,
    offset: int = 0,
    with_total: bool = True,
):
    """Return ``(jobs, total, limit, offset)``. Jobs are in reverse submission
    order (``id`` desc, which is chronological for rows created with ``utcnow``)
    and are server-side filtered + paged. ``total`` is the number of jobs
    matching the filters (skipped when ``with_total`` is false, e.g. for
    incremental pages)."""
    limit = _clamp(limit, 1, MAX_PAGE)
    offset = max(0, offset)
    clauses = _filter_clauses(
        category=category,
        status=status,
        batch_id=batch_id,
        character_id=character_id,
        scene_id=scene_id,
        source_id=source_id,
        q=q,
        date_from=date_from,
        date_to=date_to,
    )

    total = None
    if with_total:
        count_stmt = select(func.count()).select_from(Job)
        if clauses:
            count_stmt = count_stmt.where(*clauses)
        total = int(db.scalar(count_stmt) or 0)

    stmt = select(Job).options(selectinload(Job.outputs))
    if clauses:
        stmt = stmt.where(*clauses)
    stmt = stmt.order_by(Job.id.desc()).limit(limit).offset(offset)
    jobs = list(db.scalars(stmt))
    return jobs, total, limit, offset


def get_history_detail(db: Session, client_id: str) -> Job | None:
    return db.scalar(
        select(Job)
        .options(selectinload(Job.outputs))
        .where(Job.client_id == client_id)
    )


def _reference_pairs(jobs: list[Job]):
    pairs = []
    for job in jobs:
        inputs = _loads(job.inputs_json)
        for key, role in REFERENCE_ROLES:
            value = inputs.get(key)
            if isinstance(value, dict) and "asset_file_id" in value:
                try:
                    pairs.append((job.client_id, role, int(value["asset_file_id"])))
                except (TypeError, ValueError):
                    continue
    return pairs


def _asset_file_info(db: Session, file_ids) -> dict:
    """Map asset_file_id -> (asset_name, kind, thumbnail_url) in one query."""
    file_ids = {fid for fid in file_ids if fid is not None}
    if not file_ids:
        return {}
    rows = db.execute(
        select(AssetFile.id, Asset.name, Asset.kind, AssetFile.thumbnail_path)
        .join(Asset, AssetFile.asset_id == Asset.id)
        .where(AssetFile.id.in_(file_ids))
    ).all()
    return {
        row[0]: (row[1], row[2], f"/media/thumbnails/{row[0]}?v={media_token(row[3])}")
        for row in rows
    }


def build_entries(db: Session, jobs: list[Job]) -> list[HistoryEntry]:
    """Build the lightweight history-grid rows. Reference names/thumbnails are
    resolved in a single batched query so a full page costs one extra round
    trip regardless of how many references the jobs use."""
    pairs = _reference_pairs(jobs)
    info = _asset_file_info(db, {fid for _, _, fid in pairs})

    by_job: dict[str, dict] = {}
    for client_id, role, fid in pairs:
        if fid in info:
            by_job.setdefault(client_id, {})[role] = info[fid]

    entries = []
    for job in jobs:
        refs = by_job.get(job.client_id, {})
        card_refs = [
            HistoryCardRef(role=role, name=name, thumbnail_url=thumb)
            for role, (name, _kind, thumb) in refs.items()
            if name
        ]

        thumbnail_url = None
        if job.outputs:
            first = job.outputs[0]
            thumbnail_url = (
                f"/media/job-thumbnails/{first.id}?v={media_token(first.stored_path)}"
            )
        else:
            for role in ("source", "scene", "character"):
                if role in refs and refs[role][2]:
                    thumbnail_url = refs[role][2]
                    break

        entries.append(
            HistoryEntry(
                client_id=job.client_id,
                category=job.category,
                status=job.status,
                prompt=job.prompt,
                created_at=job.created_at,
                workflow_name=job.workflow_name,
                workflow_version=job.workflow_version,
                batch_id=job.batch_id,
                batch_name=job.batch_name,
                output_count=len(job.outputs),
                thumbnail_url=thumbnail_url,
                references=card_refs,
            )
        )
    return entries


def resolve_references(db: Session, job: Job) -> list[HistoryRef]:
    """Resolve the source/character/scene references a job used. A reference
    whose asset file has since been deleted is still returned, with
    ``available=False`` and no URLs, so the association is preserved and the
    page never crashes on a deleted asset."""
    inputs = _loads(job.inputs_json)
    wanted = []
    file_ids = []
    for key, role in REFERENCE_ROLES:
        value = inputs.get(key)
        if isinstance(value, dict) and "asset_file_id" in value:
            try:
                fid = int(value["asset_file_id"])
            except (TypeError, ValueError):
                continue
            wanted.append((role, fid))
            file_ids.append(fid)

    files = {}
    if file_ids:
        files = {
            f.id: f
            for f in db.scalars(
                select(AssetFile).where(AssetFile.id.in_(file_ids))
            )
        }

    refs = []
    for role, fid in wanted:
        file = files.get(fid)
        if file is None:
            refs.append(HistoryRef(role=role, asset_file_id=fid, available=False))
            continue
        asset = file.asset
        refs.append(
            HistoryRef(
                role=role,
                asset_file_id=fid,
                asset_name=asset.name if asset else None,
                kind=asset.kind if asset else None,
                thumbnail_url=(
                    f"/media/thumbnails/{fid}?v={media_token(file.thumbnail_path)}"
                ),
                original_url=f"/media/assets/{fid}?v={media_token(file.stored_path)}",
                width=file.width,
                height=file.height,
                available=True,
            )
        )
    return refs


def workflow_sampler_scheduler(workflow_id: str, version: int) -> tuple[str | None, str | None]:
    """Read ``sampler_name``/``scheduler`` from the job's pinned workflow
    template (the KSampler node). Returns ``(None, None)`` when the template is
    no longer on disk or has no KSampler node — never fabricated."""
    try:
        from app.comfyui import registry

        spec = registry.get_spec(workflow_id, version)
        template = registry.load_template(spec)
    except Exception:
        return None, None
    # Match any sampler node (KSampler / KSamplerAdvanced / …) by the presence
    # of a ``sampler_name`` input; ``scheduler`` lives in the same node.
    for node in template.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs", {}) or {}
        if "sampler_name" in inputs:
            return inputs.get("sampler_name"), inputs.get("scheduler")
    return None, None
