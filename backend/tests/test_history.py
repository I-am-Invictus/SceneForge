import test_assets  # noqa: F401  (sets SCENEFORGE_DATA_DIR before app import)
from test_assets import data_root, make_image  # noqa: E402

import uuid
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.comfyui import ComfyUIError, comfyui_client  # noqa: E402
from app.database.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Asset, AssetFile, Job, JobOutput  # noqa: E402
from app.models.setting import utcnow  # noqa: E402
from app.services import assets as asset_service  # noqa: E402

SWAP = "qwen_person_swap_v1"
EDIT = "qwen_image_edit_v1"
GEN = "qwen_image_gen_v1"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    with SessionLocal() as db:
        for job in db.query(Job).all():
            db.delete(job)
        for asset in db.query(Asset).all():
            db.delete(asset)
        db.commit()
    monkeypatch.setattr(
        comfyui_client,
        "get_queue",
        AsyncMock(side_effect=ComfyUIError("test: comfyui off")),
    )
    yield


def _job(db: Session, client_id: str, **overrides) -> Job:
    base = dict(
        client_id=client_id,
        workflow_id=GEN,
        workflow_name="Qwen Image Gen",
        category="general_generation",
        status="completed",
        prompt="a prompt",
        inputs_json='{"prompt": "a prompt", "steps": 4}',
    )
    base.update(overrides)
    job = Job(**base)
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _output(db: Session, job: Job, w: int = 320, h: int = 240) -> JobOutput:
    stored = f"generated/{job.client_id}/out-{uuid.uuid4().hex[:6]}.png"
    (data_root() / stored).parent.mkdir(parents=True, exist_ok=True)
    (data_root() / stored).write_bytes(make_image((w, h)))
    row = JobOutput(
        job_id=job.id,
        node_id="30",
        comfyui_filename="out.png",
        subfolder="",
        source_type="output",
        stored_path=stored,
        thumbnail_path=f"thumbnails/generated/{job.client_id}.jpg",
        width=w,
        height=h,
        size_bytes=100,
        mime="image/png",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _asset(db: Session, kind: str, n_files: int = 1, name: str | None = None) -> Asset:
    asset = Asset(
        kind=kind,
        name=name or f"Fix {kind} {uuid.uuid4().hex[:6]}",
        storage_dir=f"assets/{kind}/test-{uuid.uuid4().hex[:8]}",
    )
    db.add(asset)
    db.commit()
    for i in range(n_files):
        stored = f"{asset.storage_dir}/{uuid.uuid4().hex}.png"
        (data_root() / stored).parent.mkdir(parents=True, exist_ok=True)
        (data_root() / stored).write_bytes(make_image((64, 48), (200, 40, i * 60 % 250)))
        db.add(
            AssetFile(
                asset_id=asset.id,
                display_name=f"ref{i}",
                stored_path=stored,
                thumbnail_path=f"thumbnails/{kind}/{uuid.uuid4().hex}.jpg",
                width=64,
                height=48,
                size_bytes=100,
                mime="image/png",
                is_default=(i == 0),
                sort_order=i,
            )
        )
    db.commit()
    return db.get(Asset, asset.id)


def _swap_job(db, scene_file_id, char_file_id, **over) -> Job:
    inputs = {
        "scene_image": {"asset_file_id": scene_file_id},
        "character_1": {"asset_file_id": char_file_id},
        "composition_prompt": "the women",
        "steps": 25,
        "seed": "random",
    }
    import json

    return _job(
        db,
        f"swap-{uuid.uuid4().hex[:8]}",
        workflow_id=SWAP,
        workflow_name="Qwen Person Swap",
        category="character_swap",
        prompt="the women",
        inputs_json=json.dumps(inputs),
        **over,
    )


# --- listing + reverse chronological order + no retention limit -------------


def test_list_reverse_chronological_and_no_retention_limit():
    with SessionLocal() as db:
        base = utcnow()
        # inserted in submission order; created_at increases with each insert
        # (as utcnow() at submit does), so newest == highest id == job-34.
        for i in range(35):
            _job(
                db,
                f"job-{i:02d}",
                prompt=f"prompt {i}",
                created_at=base + timedelta(seconds=i),
            )
    with TestClient(app) as client:
        page = client.get("/api/history?limit=10&offset=0").json()
        assert page["total"] == 35
        assert len(page["items"]) == 10
        assert page["has_more"] is True
        # reverse chronological: newest first (job-34 is the latest)
        assert page["items"][0]["client_id"] == "job-34"
        assert page["items"][9]["client_id"] == "job-25"

        # incremental page (offset>0) skips the recount but still pages; the
        # last page holds the 5 oldest jobs (job-04 .. job-00)
        tail = client.get("/api/history?limit=10&offset=30").json()
        assert tail["total"] is None
        assert len(tail["items"]) == 5
        assert tail["has_more"] is False
        assert tail["items"][0]["client_id"] == "job-04"
        assert tail["items"][-1]["client_id"] == "job-00"

    # nothing was deleted by paging
    with SessionLocal() as db:
        assert db.query(Job).count() == 35


def test_entry_shape_and_output_count():
    with SessionLocal() as db:
        job = _job(db, "shaped")
        _output(db, job)
        _output(db, job)
    with TestClient(app) as client:
        (entry,) = client.get("/api/history").json()["items"]
        assert entry["client_id"] == "shaped"
        assert entry["category"] == "general_generation"
        assert entry["status"] == "completed"
        assert entry["output_count"] == 2
        assert entry["workflow_name"] == "Qwen Image Gen"
        assert entry["workflow_version"] == 1
        assert entry["thumbnail_url"].startswith("/media/job-thumbnails/")
        assert entry["references"] == []


# --- each generation type ----------------------------------------------------


def test_general_generation_listed():
    with SessionLocal() as db:
        _job(db, "gen-1", prompt="a red cube on a white background")
    with TestClient(app) as client:
        page = client.get("/api/history?category=general_generation").json()
        assert page["total"] == 1
        assert page["items"][0]["prompt"] == "a red cube on a white background"


def test_image_modification_source_reference_resolved():
    with SessionLocal() as db:
        asset = _asset(db, "scene", n_files=1, name="Studio")
        file_id = asset.files[0].id
        _job(
            db,
            "edit-1",
            workflow_id=EDIT,
            workflow_name="Qwen Image Edit",
            category="image_modification",
            prompt="make the background white",
            inputs_json=(
                '{"source_image": {"asset_file_id": %d}, "prompt": '
                '"make the background white", "denoise": 1, "steps": 4}' % file_id
            ),
        )
    with TestClient(app) as client:
        detail = client.get("/api/history/edit-1").json()
        assert detail["category"] == "image_modification"
        refs = detail["references"]
        assert len(refs) == 1
        assert refs[0]["role"] == "source"
        assert refs[0]["available"] is True
        assert refs[0]["asset_name"] == "Studio"
        assert refs[0]["original_url"].startswith("/media/assets/")
        # card shows the scene/source reference name
        (entry,) = client.get("/api/history?category=image_modification").json()["items"]
        assert [r["name"] for r in entry["references"]] == ["Studio"]


def test_character_swap_scene_and_character_references_resolved():
    with SessionLocal() as db:
        scene = _asset(db, "scene", n_files=1, name="Park")
        char = _asset(db, "character", n_files=1, name="Aria")
        _swap_job(db, scene.files[0].id, char.files[0].id)
    with TestClient(app) as client:
        (entry,) = client.get("/api/history?category=character_swap").json()["items"]
        names = {r["role"]: r["name"] for r in entry["references"]}
        assert names == {"scene": "Park", "character": "Aria"}
        detail = client.get(f"/api/history/{entry['client_id']}").json()
        roles = {r["role"]: r["available"] for r in detail["references"]}
        assert roles == {"scene": True, "character": True}


# --- batches -----------------------------------------------------------------


def test_multi_job_batch_each_individually_listed():
    with SessionLocal() as db:
        for i in range(4):
            _job(
                db,
                f"batchjob-{i}",
                batch_id="BATCH-1",
                batch_name="My batch",
                prompt=f"combo {i}",
            )
    with TestClient(app) as client:
        page = client.get("/api/history?batch_id=BATCH-1").json()
        assert page["total"] == 4
        ids = {e["client_id"] for e in page["items"]}
        assert ids == {f"batchjob-{i}" for i in range(4)}
        for e in page["items"]:
            assert e["batch_id"] == "BATCH-1"
            assert e["batch_name"] == "My batch"
        # detail links back to the batch
        detail = client.get("/api/history/batchjob-0").json()
        assert detail["batch_id"] == "BATCH-1"


def test_partially_completed_batch_jobs_all_listed():
    with SessionLocal() as db:
        _job(db, "part-0", batch_id="BATCH-2", batch_name="Part", status="completed")
        _job(db, "part-1", batch_id="BATCH-2", batch_name="Part", status="running")
        _job(db, "part-2", batch_id="BATCH-2", batch_name="Part", status="failed",
             error="boom")
    with TestClient(app) as client:
        page = client.get("/api/history?batch_id=BATCH-2").json()
        assert page["total"] == 3
        assert {e["status"] for e in page["items"]} == {"completed", "running", "failed"}


def test_failed_and_canceled_jobs_listed():
    with SessionLocal() as db:
        _job(db, "failed-1", status="failed", error="ComfyUI timed out")
        _job(db, "canceled-1", status="interrupted")
    with TestClient(app) as client:
        failed = client.get("/api/history?status=failed").json()["items"]
        assert [e["client_id"] for e in failed] == ["failed-1"]
        fdetail = client.get("/api/history/failed-1").json()
        assert fdetail["error"] == "ComfyUI timed out"
        canceled = client.get("/api/history?status=interrupted").json()["items"]
        assert [e["client_id"] for e in canceled] == ["canceled-1"]


# --- filters (combinable) + search + date range ------------------------------


def test_filters_are_combinable():
    with SessionLocal() as db:
        _job(db, "f1", category="character_swap", workflow_id=SWAP,
             workflow_name="Qwen Person Swap", status="completed", prompt="alpha")
        _job(db, "f2", category="character_swap", workflow_id=SWAP,
             workflow_name="Qwen Person Swap", status="failed", prompt="alpha")
        _job(db, "f3", category="general_generation", status="completed", prompt="alpha")
        _job(db, "f4", category="character_swap", workflow_id=SWAP,
             workflow_name="Qwen Person Swap", status="completed", prompt="beta")
    with TestClient(app) as client:
        # category AND status
        r = client.get("/api/history?category=character_swap&status=completed").json()
        assert {e["client_id"] for e in r["items"]} == {"f1", "f4"}
        # category AND status AND q
        r = client.get(
            "/api/history?category=character_swap&status=completed&q=alpha"
        ).json()
        assert [e["client_id"] for e in r["items"]] == ["f1"]
        # clearable: no filters returns all four
        assert client.get("/api/history").json()["total"] == 4


def test_text_search_across_prompt_and_metadata():
    with SessionLocal() as db:
        _job(db, "s1", prompt="find me please")
        _job(db, "s2", prompt="something else", batch_name="needle-batch")
        _job(db, "s3", prompt="another", workflow_name="needle-workflow")
    with TestClient(app) as client:
        assert {e["client_id"] for e in
                client.get("/api/history?q=find+me").json()["items"]} == {"s1"}
        assert {e["client_id"] for e in
                client.get("/api/history?q=needle-batch").json()["items"]} == {"s2"}
        assert {e["client_id"] for e in
                client.get("/api/history?q=needle-workflow").json()["items"]} == {"s3"}


def test_date_range_inclusive_of_whole_day():
    from datetime import date

    with SessionLocal() as db:
        base = utcnow()
        _job(db, "d0", created_at=base - timedelta(days=2))
        _job(db, "d1", created_at=base)
        _job(db, "d2", created_at=base + timedelta(days=2))
    with TestClient(app) as client:
        day0 = (base - timedelta(days=2)).date().isoformat()
        day1 = base.date().isoformat()
        # [base-2d, base] inclusive -> d0 + d1 (d2 excluded)
        r = client.get(f"/api/history?date_from={day0}&date_to={day1}").json()
        assert {e["client_id"] for e in r["items"]} == {"d0", "d1"}
        # only the latest day
        day2 = (base + timedelta(days=2)).date().isoformat()
        r = client.get(f"/api/history?date_from={day2}&date_to={day2}").json()
        assert [e["client_id"] for e in r["items"]] == ["d2"]


# --- character / scene asset filters -----------------------------------------


def test_filter_by_character_and_scene_asset():
    with SessionLocal() as db:
        char_a = _asset(db, "character", n_files=2, name="Aria")
        char_b = _asset(db, "character", n_files=1, name="Bob")
        scene_1 = _asset(db, "scene", n_files=1, name="Park")
        # job uses the SECOND reference file of char_a (exercises multi-ref asset)
        _swap_job(db, scene_1.files[0].id, char_a.files[1].id)
        _swap_job(db, scene_1.files[0].id, char_b.files[0].id)
    with TestClient(app) as client:
        by_char_a = client.get(
            f"/api/history?character_id={char_a.id}"
        ).json()
        assert by_char_a["total"] == 1
        by_char_b = client.get(f"/api/history?character_id={char_b.id}").json()
        assert by_char_b["total"] == 1
        assert by_char_a["items"][0]["client_id"] != by_char_b["items"][0]["client_id"]
        by_scene = client.get(f"/api/history?scene_id={scene_1.id}").json()
        assert by_scene["total"] == 2


# --- data integrity ----------------------------------------------------------


def test_deleted_source_asset_does_not_crash_history():
    with SessionLocal() as db:
        asset = _asset(db, "scene", n_files=1, name="Doomed")
        file_id = asset.files[0].id
        asset_id = asset.id
        _job(
            db,
            "deleted-src",
            workflow_id=EDIT,
            workflow_name="Qwen Image Edit",
            category="image_modification",
            prompt="edit it",
            inputs_json=(
                '{"source_image": {"asset_file_id": %d}, "prompt": "edit it"}'
                % file_id
            ),
        )
    with TestClient(app) as client:
        # detail before deletion: reference available
        before = client.get("/api/history/deleted-src").json()
        assert before["references"][0]["available"] is True

        # delete the asset through the real API path
        resp = client.delete(f"/api/libraries/scene/assets/{asset_id}")
        assert resp.status_code == 204, resp.text

        # history still returns the job; the reference is preserved but marked
        # unavailable, and the page does not crash
        after = client.get("/api/history/deleted-src")
        assert after.status_code == 200
        (ref,) = after.json()["references"]
        assert ref["available"] is False
        assert ref["asset_file_id"] == file_id
        assert ref["original_url"] is None
        # the list still includes the job
        assert client.get("/api/history").json()["total"] == 1


# --- workflow version pinning ------------------------------------------------


def test_detail_reads_pinned_version_sampler_and_graceful_on_missing():
    with SessionLocal() as db:
        _swap_job(db, 999999, 999999)  # refs deleted -> unavailable, fine
        _job(db, "oldver", workflow_id=GEN, workflow_version=1)
        _job(db, "ghostver", workflow_id=GEN, workflow_version=99)
    with TestClient(app) as client:
        old = client.get("/api/history/oldver").json()
        # v1 template is on disk -> real sampler/scheduler, not fabricated
        assert old["workflow_version"] == 1
        assert old["sampler"] == "euler"
        assert old["scheduler"] == "simple"
        # a version that no longer exists on disk degrades to None, no crash
        ghost = client.get("/api/history/ghostver")
        assert ghost.status_code == 200
        assert ghost.json()["sampler"] is None
        assert ghost.json()["scheduler"] is None


def test_404_for_unknown_job():
    with TestClient(app) as client:
        assert client.get("/api/history/does-not-exist").status_code == 404
