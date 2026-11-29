from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.jobs import _serialize
from app.database.db import get_db
from app.models import Job
from app.schemas import JobError
from app.schemas.jobs import BatchCreateRequest, BatchOut, BatchSummary
from app.services import batch
from app.services.reset import ResetInProgress, writer_guard

router = APIRouter(tags=["batches"])


def _to_batch_out(
    batch_id: str, jobs: list[Job], with_jobs: bool
) -> BatchOut:
    representative = jobs[0]
    return BatchOut(
        batch_id=batch_id,
        name=representative.batch_name or "",
        category=representative.category,
        workflow_id=representative.workflow_id,
        created_at=min(j.created_at for j in jobs),
        status=batch.batch_status(jobs),
        summary=BatchSummary(**batch._summary(jobs)),
        jobs=[_serialize(j) for j in jobs] if with_jobs else [],
    )


@router.post("/api/batches", response_model=BatchOut, status_code=201)
async def create_batch(
    payload: BatchCreateRequest, db: Session = Depends(get_db)
):
    try:
        with writer_guard():
            batch_id, _name, jobs = await batch.create_batch(db, payload)
    except ResetInProgress as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return _to_batch_out(batch_id, jobs, with_jobs=True)


@router.get("/api/batches", response_model=list[BatchOut])
async def list_batches(limit: int = 25, db: Session = Depends(get_db)):
    groups = batch.list_batches(db, limit=limit)
    return [_to_batch_out(batch_id, jobs, with_jobs=False) for batch_id, jobs in groups]


@router.get("/api/batches/{batch_id}", response_model=BatchOut)
async def get_batch(batch_id: str, db: Session = Depends(get_db)):
    try:
        jobs = batch.get_batch(db, batch_id)
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return _to_batch_out(batch_id, jobs, with_jobs=True)


@router.post("/api/batches/{batch_id}/cancel", response_model=BatchOut)
async def cancel_batch(batch_id: str, db: Session = Depends(get_db)):
    try:
        jobs = await batch.cancel_batch(db, batch_id)
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return _to_batch_out(batch_id, jobs, with_jobs=True)


@router.delete("/api/batches/{batch_id}", response_model=BatchOut)
async def remove_batch(batch_id: str, db: Session = Depends(get_db)):
    try:
        jobs = batch.remove_batch(db, batch_id)
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return _to_batch_out(batch_id, jobs, with_jobs=True)
