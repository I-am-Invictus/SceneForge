"""Batch generation: turn a (Character, Scene) selection into a set of jobs.

A batch is deliberately **not** a new execution engine. It is a set of
ordinary, independently-queued SceneForge jobs that share a ``batch_id``. Each
job is
created through the same :func:`generation.submit_generation` path a single
character-swap uses, so the dispatcher/monitor/queue treat batch jobs exactly
like any other job — one ComfyUI failure never blocks its siblings, and a
restart never re-submits one twice.

The only genuinely new logic here is (a) combining the shared "universal
reference instructions" + subject into each job's prompt without overwriting
the per-job references, and (b) grouping jobs by ``batch_id`` for tracking.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.comfyui.adapter import WorkflowAdapter
from app.comfyui.registry import load_template
from app.config import get_settings
from app.models import Asset, AssetFile, Job, RegisteredWorkflow
from app.models.job import ACTIVE_STATUSES
from app.schemas import JobError
from app.schemas.jobs import BatchAssetSelection, BatchCreateRequest
from app.services import generation, job_outputs
from app.services.monitor import job_monitor

# Conventional image-input names of the character_swap workflow: the scene to
# edit and the character to swap in. A batch job always carries both.
SCENE_INPUT = "scene_image"
CHARACTER_INPUT = "character_1"

# Optional subject of the person in the scene, appended to the universal
# instructions. Kept as data (not hardcoded into a prompt) so it stays
# user-configurable and easy to inspect.
SUBJECT_CLAUSE = {
    "male": "The person in the scene must be male.",
    "female": "The person in the scene must be female.",
}


def build_effective_prompt(
    base_prompt: str,
    universal_instructions: str,
    subject: str,
) -> str:
    """Combine the base instruction with the universal reference instructions.

    The universal instructions (and the optional subject clause) are **appended**
    to the base "who to replace" prompt with a clear sentence boundary, so they
    only *add* shared constraints — they never overwrite character- or
    scene-specific text. All jobs in a batch share the same base/universal/
    subject, so they all get the identical effective prompt.
    """
    parts: list[str] = []
    universal = (universal_instructions or "").strip()
    if universal:
        parts.append(universal)
    clause = SUBJECT_CLAUSE.get(subject)
    if clause:
        parts.append(clause)
    # Normalize sentence boundaries: strip each part's trailing period(s) and
    # rejoin with a single ". " so the result has clean, predictable periods
    # (no doubled periods when the user typed their own).
    universal_text = ". ".join(p.rstrip(". \t").rstrip() for p in parts).strip()

    base = (base_prompt or "").strip().rstrip(". \t").rstrip()
    if base and universal_text:
        return f"{base}. {universal_text}"
    return base or universal_text


def _load_side_refs(db: Session, sel: BatchAssetSelection, expected_kind: str, label: str) -> list[int]:
    """Load and validate one side of a batch selection.

    Returns the list of reference file ids to use. Every error names the asset
    so the caller (and the user, via the API message) can see exactly which
    asset is the problem. A selected asset with no usable references is an
    error, never a silent skip — an empty asset must not quietly drop out of
    the cross-product.
    """
    asset = db.get(Asset, sel.asset_id)
    if asset is None:
        raise JobError(422, f"{label} asset {sel.asset_id} was not found")
    if asset.kind != expected_kind:
        raise JobError(422, f"{label} asset '{asset.name}' is not a {expected_kind}")
    if not sel.ref_ids:
        raise JobError(
            422, f"{label} asset '{asset.name}' has no reference images selected"
        )
    root = get_settings().data_dirs["base"].resolve()
    valid: list[int] = []
    seen: set[int] = set()
    for ref_id in sel.ref_ids:
        if ref_id in seen:
            continue
        seen.add(ref_id)
        file = db.get(AssetFile, ref_id)
        if file is None:
            raise JobError(422, f"Reference for '{asset.name}' not found (id {ref_id})")
        if file.asset_id != asset.id:
            raise JobError(
                422, f"Reference {ref_id} does not belong to '{asset.name}'"
            )
        if file.asset.kind != expected_kind:
            raise JobError(
                422, f"Reference {ref_id} for '{asset.name}' is not a {expected_kind}"
            )
        path = (root / file.stored_path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise JobError(422, f"Reference {ref_id} for '{asset.name}' has no file on disk")
        valid.append(ref_id)
    if not valid:
        raise JobError(422, f"{label} asset '{asset.name}' has no reference images selected")
    return valid


def _jobs_for_batch(db: Session, batch_id: str) -> list[Job]:
    return list(
        db.scalars(
            select(Job).where(Job.batch_id == batch_id).order_by(Job.id)
        )
    )


def _summary(jobs: list[Job]) -> dict:
    return {
        "total": len(jobs),
        "completed": sum(1 for j in jobs if j.status == "completed"),
        "running": sum(1 for j in jobs if j.status == "running"),
        "queued": sum(1 for j in jobs if j.status in ("pending", "dispatching", "queued")),
        "canceled": sum(1 for j in jobs if j.status == "interrupted"),
        "failed": sum(1 for j in jobs if j.status == "failed"),
    }


def batch_status(jobs: list[Job]) -> str:
    """Derive an accurate batch status from the actual states of its jobs.

    A batch is just a group of jobs; this rollup reflects reality:

    - ``canceling``  — a cancellation was requested but some jobs are not yet
      terminal (the batch is being torn down).
    - ``running`` / ``queued`` — actively executing / waiting, not being canceled.
    - Once every job is terminal: ``completed`` (all completed),
      ``partially_completed`` (some completed, some canceled/failed),
      ``canceled`` (none completed, at least one canceled or a cancel was
      requested), else ``failed``.

    A mix of completed and canceled jobs is therefore ``partially_completed`` —
    never incorrectly reported as fully canceled or fully completed.
    """
    total = len(jobs)
    if total == 0:
        return "queued"
    completed = sum(1 for j in jobs if j.status == "completed")
    interrupted = sum(1 for j in jobs if j.status == "interrupted")
    running = sum(1 for j in jobs if j.status == "running")
    cancel_requested = any(j.cancel_requested for j in jobs)
    if any(j.status in ACTIVE_STATUSES for j in jobs):
        if cancel_requested:
            return "canceling"
        return "running" if running else "queued"
    if completed == total:
        return "completed"
    if completed > 0:
        return "partially_completed"
    if cancel_requested or interrupted > 0:
        return "canceled"
    return "failed"


async def create_batch(
    db: Session, request: BatchCreateRequest
) -> tuple[str, str, list[Job]]:
    """Validate a batch and enqueue one ``pending`` job per combination.

    The client sends which assets and which of their references to use; the
    server expands the full cross-product — every included reference of the
    single asset against every included reference of each many-side asset —
    into one job per (scene reference, character reference) pair. This is the
    fix for the old behavior, which used only each asset's default reference.

    Returns ``(batch_id, name, jobs)``. All validation happens up front so a
    bad or empty selection rejects the whole batch — no partial batch is ever
    created, and an asset with no references names itself in the error.
    """
    spec = generation.get_spec(request.workflow_id)
    generation.sync_registry(db)
    row = db.get(RegisteredWorkflow, request.workflow_id)
    if row is None or not row.enabled:
        raise JobError(409, f"Workflow {request.workflow_id} is disabled")
    template = load_template(spec)
    integrity = WorkflowAdapter(spec, template).check_template_integrity()
    if integrity:
        raise JobError(500, "Workflow template error: " + "; ".join(integrity))
    if SCENE_INPUT not in spec.inputs or CHARACTER_INPUT not in spec.inputs:
        raise JobError(
            409,
            "The selected workflow does not accept a scene_image and "
            "character_1 input",
        )

    # Which asset kind lives on each side.
    if request.direction == "character_to_scenes":
        single_kind, many_kind = "character", "scene"
    else:
        single_kind, many_kind = "scene", "character"

    single_refs = _load_side_refs(db, request.single, single_kind, "The selected")
    many_sides: list[tuple[int, list[int]]] = []
    for sel in request.many:
        refs = _load_side_refs(db, sel, many_kind, "A batch")
        many_sides.append((sel.asset_id, refs))

    # Expand the cross-product. ``combos`` holds (scene_file_id,
    # character_file_id) pairs — the exact reference images each job will use,
    # so the batch never substitutes a different (e.g. default) reference.
    combos: list[tuple[int, int]] = []
    for _asset_id, many_refs in many_sides:
        for single_ref in single_refs:
            for many_ref in many_refs:
                if request.direction == "character_to_scenes":
                    combos.append((many_ref, single_ref))
                else:
                    combos.append((single_ref, many_ref))

    if not combos:
        raise JobError(422, "A batch needs at least one combination")

    # Configurable safeguard for unexpectedly large batches: reject (never
    # truncate) so the user can narrow the selection.
    max_jobs = get_settings().sceneforge_max_batch_jobs
    if len(combos) > max_jobs:
        raise JobError(
            422,
            f"This batch would create {len(combos)} jobs, which exceeds the "
            f"limit of {max_jobs}. Select fewer references or assets and try "
            f"again.",
        )

    settings = request.settings
    effective_prompt = build_effective_prompt(
        settings.composition_prompt,
        settings.universal_instructions,
        settings.subject,
    )
    batch_id = uuid.uuid4().hex
    name = request.batch_name.strip() or f"Batch of {len(combos)} swaps"

    jobs: list[Job] = []
    for scene_ref, character_ref in combos:
        values = {
            SCENE_INPUT: {"asset_file_id": scene_ref},
            CHARACTER_INPUT: {"asset_file_id": character_ref},
            "composition_prompt": effective_prompt,
            "swap_mode": settings.swap_mode,
            "steps": settings.steps,
            "seed": settings.seed,
        }
        jobs.append(
            await generation.submit_generation(
                db,
                request.workflow_id,
                values,
                batch_id=batch_id,
                batch_name=name,
            )
        )
    return batch_id, name, jobs


def get_batch(db: Session, batch_id: str) -> list[Job]:
    jobs = _jobs_for_batch(db, batch_id)
    if not jobs:
        raise JobError(404, "Batch not found")
    return jobs


def list_batches(db: Session, limit: int = 25) -> list[tuple[str, list[Job]]]:
    """Return the ``limit`` most recently *created* batches as
    ``(batch_id, jobs)``, newest first.

    A batch has no row of its own — it is a group of jobs that share a
    ``batch_id`` — so its creation time is the earliest of its jobs'
    ``created_at`` (the moment the first job in it was made). Both the recency
    ranking and the row limit are applied in the database (a ``GROUP BY …
    ORDER BY … LIMIT``), so only the selected batches' jobs are loaded rather
    than every batch job in the table. The ``MAX(id)`` tie-break keeps the
    order deterministic when two batches share a creation timestamp, so a
    refresh never reorders, skips, or duplicates a batch.
    """
    batch_created = func.min(Job.created_at).label("batch_created")
    new_limit = max(1, min(limit, 100))
    recent_ids = [
        row[0]
        for row in db.execute(
            select(Job.batch_id, batch_created)
            .where(Job.batch_id.isnot(None))
            .group_by(Job.batch_id)
            .order_by(batch_created.desc(), func.max(Job.id).desc())
            .limit(new_limit)
        )
    ]
    if not recent_ids:
        return []
    jobs = list(
        db.scalars(select(Job).where(Job.batch_id.in_(recent_ids)).order_by(Job.id))
    )
    groups: dict[str, list[Job]] = {}
    for job in jobs:
        groups.setdefault(job.batch_id, []).append(job)
    # Preserve the database-computed recency order. Every id came from a real
    # job row, so each is present in ``groups``.
    return [(batch_id, groups[batch_id]) for batch_id in recent_ids]


async def cancel_batch(db: Session, batch_id: str) -> list[Job]:
    """Request cancellation of the whole batch, then stop every active job.

    Idempotent: re-running just re-asserts the marker and re-issues interrupts
    for any job still active. Completed/failed jobs are never touched, so their
    outputs are preserved.

    The durable ``cancel_requested`` marker is committed first, so the dispatcher
    stops dispatching this batch's pending jobs immediately; the per-job stops
    that follow finalize the ones already in flight (not-started ones in place,
    submitted ones via the ComfyUI interrupt, with running jobs confirmed by the
    monitor).
    """
    jobs = _jobs_for_batch(db, batch_id)
    if not jobs:
        raise JobError(404, "Batch not found")
    # 1) Mark the batch as cancellation-requested (durable + idempotent). This is
    #    the guard that keeps the dispatcher from dispatching any remaining
    #    pending job in the batch, now and across restarts.
    for job in jobs:
        job.cancel_requested = True
    db.commit()
    db.expire_all()
    # 2) Stop / interrupt every job that is still active.
    for job in _jobs_for_batch(db, batch_id):
        if job.status in ACTIVE_STATUSES:
            await job_monitor.cancel(job.client_id)
    db.expire_all()
    return _jobs_for_batch(db, batch_id)


def remove_batch(db: Session, batch_id: str) -> list[Job]:
    """Remove every not-started job in the batch (existing remove behavior).

    Only ``pending``/``dispatching`` jobs are dropped. Started, completed, and
    failed jobs are left exactly as they are, so removing a batch never deletes
    completed outputs.
    """
    jobs = _jobs_for_batch(db, batch_id)
    if not jobs:
        raise JobError(404, "Batch not found")
    for job in list(jobs):
        if job.status in ("pending", "dispatching"):
            job_outputs.remove_job(db, job.client_id)
    db.expire_all()
    return _jobs_for_batch(db, batch_id)
