"""Ownership-safe cleanup of SceneForge's temporary ComfyUI artifacts.

SceneForge uploads input copies to ComfyUI, runs the prompt, and (for its own
workflows) ComfyUI also writes generated ``output`` files and intermediate
``temp`` files. ComfyUI never deletes any of these, so they accumulate and stay
visible in the ComfyUI UI. This module removes, for a job that has reached a
terminal state **and** whose outputs have been safely stored in SceneForge's own
persistent storage:

  * the uploaded input copies (tracked on the job, not guessed by name),
  * the generated output copies SceneForge has a copy of,
  * intermediate ``temp`` files produced by the job's execution,
  * the job's ComfyUI history entry (and any asset-library record it created).

Safety rules:
  * Only files SceneForge can positively attribute to a specific job are
    removed: inputs by the exact names it tracked, output/temp files by the
    entries in *that job's own* ComfyUI history, and the history entry by the
    job's own prompt id. Manually-uploaded images, unrelated workflows' outputs,
    models, LoRAs, checkpoints, custom nodes, and workflow JSONs are never
    touched.
  * A generated ``output`` file is deleted only when SceneForge has persisted a
    copy of it (a ``JobOutput`` row with a stored path). An output with no
    stored copy is left untouched so the only remaining copy is never deleted.
  * ``temp`` files are always removed — SceneForge never stores them.
  * Everything is best-effort and idempotent: a file that is already gone is a
    no-op, and a cleanup failure never changes the job's generation status
    (cleanup only runs once the job is already terminal).
"""
import json
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.comfyui import ComfyUIError, comfyui_client
from app.config import get_settings
from app.models import Job
from app.models.job import TERMINAL_STATUSES

logger = logging.getLogger(__name__)

# How many terminal jobs the sweep attempts per monitor cycle. Bounding it keeps
# a large backlog (or a burst of finished jobs) from hammering ComfyUI/the disk
# in one pass; the remainder drains over the following cycles.
SWEEP_BATCH = 20
# Give up on a job's cleanup after this many sweep attempts and mark it done, so
# a persistently-failing cleanup (e.g. a locked file) is logged once rather than
# retried on every cycle forever.
CLEANUP_MAX_ATTEMPTS = 30
# ComfyUI file types -> the directory under the storage root that backs them.
# Only these are ever touched; any other type is ignored.
_TYPE_DIR = {"input": "input", "output": "output", "temp": "temp"}


def iter_output_images(node_output: dict):
    """Yield every image entry (``{filename, subfolder, type, ...}``) in a node's
    output, across any image list (``images``, ``a_images``, ``b_images``)."""
    for value in node_output.values():
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict) and item.get("filename"):
                yield item


def _resolve_target(root: Path, dir_name: str, subfolder: str, name: str) -> Path | None:
    base = (root / dir_name).resolve()
    target = (base / (subfolder or "") / name).resolve()
    if not target.is_relative_to(base):
        return None  # would escape the intended dir
    return target


def _delete_file(root: Path, dir_name: str, subfolder: str, name: str) -> bool:
    """Delete one file under ``root/<dir_name>``. Returns True when the file is
    now gone (deleted or already absent); False on a real error (logged)."""
    target = _resolve_target(root, dir_name, subfolder, name)
    if target is None:
        logger.warning(
            "ComfyUI cleanup: refusing to delete %r outside the %s dir (subfolder %r)",
            name,
            dir_name,
            subfolder,
        )
        return False
    if not target.is_file():
        return True  # already gone — idempotent
    try:
        target.unlink()
        return True
    except OSError as exc:
        logger.warning("ComfyUI cleanup: could not delete %s: %s", target, exc)
        return False


async def _clear_history(base_url: str, prompt_id: str) -> bool:
    try:
        await comfyui_client.clear_history(base_url, [prompt_id])
        return True
    except ComfyUIError as exc:
        logger.warning("ComfyUI cleanup: history clear failed for %s: %s", prompt_id, exc)
        return False


async def _delete_asset(base_url: str, asset_id: str) -> None:
    # Best effort: a 503 (asset feature off) or 404 is fine — the underlying
    # file is removed by the filesystem delete regardless.
    try:
        await comfyui_client.delete_asset(base_url, asset_id)
    except ComfyUIError:
        pass


def _load_inputs(raw: str | None) -> list[dict]:
    """Parse the tracked input list. Tolerates the legacy string-list shape."""
    try:
        data = json.loads(raw or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for rec in data:
        if isinstance(rec, dict) and rec.get("name"):
            out.append(rec)
        elif isinstance(rec, str) and rec:
            out.append({"name": rec, "subfolder": "", "asset_id": None})
    return out


async def cleanup_job(db: Session, job: Job, base_url: str) -> bool:
    """Clean up one terminal job's ComfyUI artifacts.

    Returns True when the job is now marked ``comfyui_cleaned`` (success, or the
    retry bound was reached). Never raises: a partial failure is logged and, if
    within the retry bound, the job stays uncleaned so the next sweep retries.
    """
    if job.comfyui_cleaned:
        return True
    attempts = (job.comfyui_cleanup_attempts or 0) + 1
    job.comfyui_cleanup_attempts = attempts

    root_raw = get_settings().sceneforge_comfyui_storage_root
    root = Path(root_raw).resolve() if root_raw else None
    if root is not None and not root.is_dir():
        logger.warning(
            "ComfyUI storage root %r is not a directory; skipping file deletion", root_raw
        )
        root = None

    # The ComfyUI output filenames SceneForge has safely stored a copy of — the
    # only outputs it is safe to delete from ComfyUI.
    persisted = {o.comfyui_filename for o in job.outputs if o.stored_path}

    hard_fail = False
    removed: list[str] = []

    # 1) Uploaded input copies (tracked on the job, exact names).
    for rec in _load_inputs(job.comfyui_input_files):
        if root is not None:
            if _delete_file(root, "input", rec.get("subfolder", ""), rec["name"]):
                removed.append(f"input/{rec['name']}")
            else:
                hard_fail = True
        if rec.get("asset_id"):
            await _delete_asset(base_url, rec["asset_id"])
            removed.append(f"asset/{rec['asset_id']}")

    # 2) Generated output + intermediate temp files. Enumerate from the job's own
    #    history (covers temp files SceneForge never stored) and also add any
    #    persisted output directly (covers a job whose history is already gone).
    to_delete: set[tuple[str, str, str]] = set()
    for o in job.outputs:
        if o.stored_path:
            d = _TYPE_DIR.get(o.source_type or "output", "output")
            to_delete.add((d, o.subfolder or "", o.comfyui_filename))
    if job.comfyui_prompt_id:
        try:
            history = await comfyui_client.get_history(base_url, job.comfyui_prompt_id)
        except ComfyUIError:
            history = None
        if history:
            for node_output in (history.get("outputs") or {}).values():
                for img in iter_output_images(node_output):
                    name = img.get("filename")
                    ftype = img.get("type", "output")
                    sub = img.get("subfolder", "")
                    if ftype == "output" and name not in persisted:
                        continue  # preserve an output SceneForge has no copy of
                    d = _TYPE_DIR.get(ftype)
                    if d is None:
                        continue  # unknown type — leave it untouched
                    to_delete.add((d, sub, name))
    if root is not None:
        for d, sub, name in to_delete:
            if _delete_file(root, d, sub, name):
                removed.append(f"{d}/{name}")
            else:
                hard_fail = True

    # 3) The job's history entry, so it stops showing in ComfyUI's queue/history.
    if job.comfyui_prompt_id:
        if await _clear_history(base_url, job.comfyui_prompt_id):
            removed.append("history")
        else:
            hard_fail = True

    if (not hard_fail) or attempts >= CLEANUP_MAX_ATTEMPTS:
        job.comfyui_cleaned = True
    db.commit()
    if job.comfyui_cleaned:
        logger.info(
            "ComfyUI cleanup for job %s (%s): removed %d artifact(s): %s",
            job.client_id,
            job.status,
            len(removed),
            ", ".join(removed) if removed else "none",
        )
    else:
        logger.warning(
            "ComfyUI cleanup for job %s incomplete (attempt %d/%d); will retry next sweep",
            job.client_id,
            attempts,
            CLEANUP_MAX_ATTEMPTS,
        )
    return bool(job.comfyui_cleaned)


async def sweep(db: Session, base_url: str, active_prompt_ids: set[str]) -> int:
    """Clean up terminal, not-yet-cleaned jobs (bounded per call).

    A job whose prompt is still in ComfyUI's active queue is skipped so cleanup
    never races an in-flight inference (e.g. a just-interrupted job ComfyUI is
    still winding down). Returns the number of jobs cleaned this call.
    """
    candidates = list(
        db.scalars(
            select(Job)
            .where(Job.status.in_(TERMINAL_STATUSES), Job.comfyui_cleaned.is_(False))
            .order_by(Job.id.asc())
            .limit(SWEEP_BATCH)
        )
    )
    cleaned = 0
    for job in candidates:
        if job.comfyui_prompt_id and job.comfyui_prompt_id in active_prompt_ids:
            continue
        if await cleanup_job(db, job, base_url):
            cleaned += 1
    return cleaned
