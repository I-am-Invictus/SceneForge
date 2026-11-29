import test_assets  # noqa: F401  (sets SCENEFORGE_DATA_DIR before app import)
from test_batch import (  # noqa: E402
    _make_asset,
    job_dispatcher,
)

import asyncio
from unittest.mock import AsyncMock

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.comfyui import ComfyUIError, comfyui_client  # noqa: E402
from app.database.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Job  # noqa: E402
from app.models.setting import utcnow  # noqa: E402
from app.services import batch  # noqa: E402
from app.services import generation  # noqa: E402
from app.services import monitor as monitor_module  # noqa: E402

job_monitor = monitor_module.job_monitor


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    # Clean jobs + default ComfyUI unreachable so any dispatcher task a TestClient
    # lifespan starts is a no-op. Tests that need ComfyUI mock the client methods.
    with SessionLocal() as db:
        for job in db.query(Job).all():
            db.delete(job)
        db.commit()
    monkeypatch.setattr(
        comfyui_client,
        "get_queue",
        AsyncMock(side_effect=ComfyUIError("test: comfyui off")),
    )
    yield


def _make_batch(client: TestClient, *, n_jobs: int) -> str:
    """Create a one-character (1 ref) × n-scenes (1 ref each) batch; returns the id."""
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scenes = [_make_asset(db, "scene", n_files=1) for _ in range(n_jobs)]
        payload = {
            "workflow_id": "qwen_person_swap_v1",
            "batch_name": "cancel-test",
            "direction": "character_to_scenes",
            "settings": {
                "composition_prompt": "the person",
                "universal_instructions": "",
                "subject": "unspecified",
                "swap_mode": True,
                "steps": 5,
                "seed": "random",
            },
            "single": {"asset_id": character.id, "ref_ids": [character.files[0].id]},
            "many": [{"asset_id": s.id, "ref_ids": [s.files[0].id]} for s in scenes],
        }
    res = client.post("/api/batches", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["batch_id"]


def test_cancel_pending_batch_all_interrupted_and_never_dispatched(monkeypatch):
    submit_mock = AsyncMock(return_value="p")
    monkeypatch.setattr(comfyui_client, "submit_prompt", submit_mock)
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=3)
        res = client.post(f"/api/batches/{batch_id}/cancel")
        assert res.status_code == 200, res.text
        assert all(j["status"] == "interrupted" for j in res.json()["jobs"])
        detail = client.get(f"/api/batches/{batch_id}").json()
        assert detail["status"] == "canceled"
        assert detail["summary"]["canceled"] == 3
        assert detail["summary"]["failed"] == 0
        assert detail["summary"]["completed"] == 0
    # The dispatcher must never hand these to ComfyUI.
    asyncio.run(job_dispatcher._dispatch_cycle())
    assert submit_mock.await_count == 0
    with SessionLocal() as db:
        rows = db.query(Job).filter_by(batch_id=batch_id).all()
        assert all(r.status == "interrupted" for r in rows)


def test_cancel_batch_is_idempotent():
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=2)
        r1 = client.post(f"/api/batches/{batch_id}/cancel")
        r2 = client.post(f"/api/batches/{batch_id}/cancel")
        assert r1.status_code == 200, r1.text
        assert r2.status_code == 200, r2.text
        assert all(j["status"] == "interrupted" for j in r2.json()["jobs"])
        assert client.get(f"/api/batches/{batch_id}").json()["status"] == "canceled"


def test_cancel_running_job_waits_for_confirmation(monkeypatch):
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=1)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.status = "running"
        job.comfyui_prompt_id = "p_running"
        job.progress = 0.4
        db.commit()
        client_id = job.client_id
    interrupt_mock = AsyncMock()
    monkeypatch.setattr(comfyui_client, "interrupt", interrupt_mock)
    assert asyncio.run(job_monitor.cancel(client_id)) is True
    # The interrupt was issued to ComfyUI ...
    assert interrupt_mock.await_count == 1
    assert interrupt_mock.await_args[0][1] == "p_running"
    # ... but the job is NOT marked interrupted yet — the monitor confirms the stop.
    with SessionLocal() as db:
        row = db.query(Job).filter_by(client_id=client_id).first()
        assert row.status == "running"


def test_cancel_queued_job_interrupts_and_marks(monkeypatch):
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=1)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.status = "queued"
        job.comfyui_prompt_id = "p_queued"
        db.commit()
        client_id = job.client_id
    interrupt_mock = AsyncMock()
    monkeypatch.setattr(comfyui_client, "interrupt", interrupt_mock)
    assert asyncio.run(job_monitor.cancel(client_id)) is True
    assert interrupt_mock.await_count == 1
    with SessionLocal() as db:
        row = db.query(Job).filter_by(client_id=client_id).first()
        assert row.status == "interrupted"
        assert row.finished_at is not None


def test_dispatch_job_aborts_for_canceled_pending(monkeypatch):
    # Even if dispatch_job is invoked on a job whose batch cancel was requested,
    # the claim CAS fails and the job is never submitted to ComfyUI.
    submit_mock = AsyncMock(return_value="p")
    monkeypatch.setattr(comfyui_client, "submit_prompt", submit_mock)
    monkeypatch.setattr(
        comfyui_client, "upload_image", AsyncMock(return_value=("sf.png", None))
    )
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=1)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.cancel_requested = True  # cancel landed before dispatch
        db.commit()
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        asyncio.run(generation.dispatch_job(db, job))
    assert submit_mock.await_count == 0
    with SessionLocal() as db:
        row = db.query(Job).filter_by(batch_id=batch_id).first()
        assert row.status == "pending"  # not dispatched, never submitted


def test_restart_recovers_canceled_pending():
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=1)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.cancel_requested = True  # cancel set the flag; shutdown before stop
        db.commit()
    job_dispatcher.reconcile_interrupted()
    with SessionLocal() as db:
        row = db.query(Job).filter_by(batch_id=batch_id).first()
        assert row.status == "interrupted"


def test_restart_recovers_canceled_dispatching_as_interrupted():
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=1)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.status = "dispatching"  # crashed mid-dispatch, never submitted
        job.comfyui_prompt_id = None
        job.cancel_requested = True
        db.commit()
    job_dispatcher.reconcile_interrupted()
    with SessionLocal() as db:
        row = db.query(Job).filter_by(batch_id=batch_id).first()
        assert row.status == "interrupted"
        assert "cancel" in (row.error or "").lower()


def test_batch_status_derivation():
    def _syn(status, cancel_requested=False):
        return Job(status=status, cancel_requested=cancel_requested)

    assert batch.batch_status([_syn("completed"), _syn("completed")]) == "completed"
    assert batch.batch_status([_syn("completed"), _syn("interrupted")]) == (
        "partially_completed"
    )
    assert batch.batch_status([_syn("interrupted"), _syn("interrupted")]) == "canceled"
    assert batch.batch_status([_syn("running", True), _syn("pending", True)]) == "canceling"
    assert batch.batch_status([_syn("running"), _syn("pending")]) == "running"
    assert batch.batch_status([_syn("pending"), _syn("queued")]) == "queued"
    assert batch.batch_status([_syn("failed"), _syn("failed")]) == "failed"
    assert batch.batch_status([]) == "queued"


def test_canceling_batch_status_transitions_to_canceled(monkeypatch):
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=1)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.status = "running"
        job.comfyui_prompt_id = "p_r"
        job.cancel_requested = True
        db.commit()
        running_id = job.client_id
    monkeypatch.setattr(comfyui_client, "interrupt", AsyncMock())
    asyncio.run(job_monitor.cancel(running_id))
    # Still running (not yet confirmed) -> the batch is "canceling".
    with TestClient(app) as client:
        assert client.get(f"/api/batches/{batch_id}").json()["status"] == "canceling"
    # The monitor confirms the stop (WS execution_interrupted / resync).
    with SessionLocal() as db:
        job = db.query(Job).filter_by(batch_id=batch_id).first()
        job.status = "interrupted"
        job.finished_at = utcnow()
        db.commit()
    with TestClient(app) as client:
        assert client.get(f"/api/batches/{batch_id}").json()["status"] == "canceled"


def test_batch_status_partial_when_mixed(monkeypatch):
    with TestClient(app) as client:
        batch_id = _make_batch(client, n_jobs=2)
    with SessionLocal() as db:
        jobs = db.query(Job).filter_by(batch_id=batch_id).order_by(Job.id).all()
        jobs[0].status = "completed"
        jobs[0].finished_at = utcnow()
        jobs[1].status = "interrupted"
        jobs[1].cancel_requested = True
        jobs[1].finished_at = utcnow()
        db.commit()
    with TestClient(app) as client:
        detail = client.get(f"/api/batches/{batch_id}").json()
        assert detail["status"] == "partially_completed"
        assert detail["summary"]["completed"] == 1
        assert detail["summary"]["canceled"] == 1
