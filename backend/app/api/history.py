from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.jobs import _serialize
from app.database.db import get_db
from app.schemas.jobs import HistoryDetail, HistoryPage
from app.services import history

router = APIRouter(tags=["history"])


@router.get("/api/history", response_model=HistoryPage)
def list_history(
    category: str | None = None,
    status: str | None = None,
    batch_id: str | None = None,
    character_id: int | None = None,
    scene_id: int | None = None,
    source_id: int | None = None,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(history.DEFAULT_PAGE, ge=1, le=history.MAX_PAGE),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """Server-side filtered, paginated list of past generations.

    All filters are combinable (AND). ``date_from``/``date_to`` are calendar
    dates and inclusive of the whole day. The response carries a matching
    ``total`` (only on the first page) and ``has_more`` so the client can do
    incremental loading. There is no retention limit: older records remain
    queryable at any offset.
    """
    jobs, total, limit, offset = history.list_history(
        db,
        category=category,
        status=status,
        batch_id=batch_id,
        character_id=character_id,
        scene_id=scene_id,
        source_id=source_id,
        q=q,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
        with_total=(offset == 0),
    )
    items = history.build_entries(db, jobs)
    has_more = (
        len(items) == limit if total is None else (offset + len(items)) < total
    )
    return HistoryPage(
        items=items, total=total, limit=limit, offset=offset, has_more=has_more
    )


@router.get("/api/history/{client_id}", response_model=HistoryDetail)
def get_history_detail(client_id: str, db: Session = Depends(get_db)):
    """Full record for one historical generation: the serialized job, its
    resolved source/character/scene references (with availability), and the
    sampler/scheduler from the pinned workflow template."""
    job = history.get_history_detail(db, client_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    base = _serialize(job)
    sampler, scheduler = history.workflow_sampler_scheduler(
        job.workflow_id, job.workflow_version
    )
    return HistoryDetail(
        **base.model_dump(),
        references=history.resolve_references(db, job),
        sampler=sampler,
        scheduler=scheduler,
    )
