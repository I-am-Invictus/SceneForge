import test_assets  # noqa: F401  (sets SCENEFORGE_DATA_DIR before app import)
from test_assets import data_root, make_image  # noqa: E402

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.comfyui import ComfyUIError, comfyui_client  # noqa: E402
from app.database.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Asset, AssetFile, Job  # noqa: E402
from app.services import batch  # noqa: E402
from app.services import dispatcher as dispatcher_module  # noqa: E402
from app.schemas.jobs import BatchCreateRequest  # noqa: E402
from app.schemas.jobs import BatchCombinationIn, BatchSettings  # noqa: E402

SWAP = "qwen_person_swap_v1"
job_dispatcher = dispatcher_module.job_dispatcher


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    # Clean jobs + default ComfyUI unreachable so any dispatcher task a TestClient
    # lifespan starts is a no-op. Tests needing ComfyUI mock the client methods.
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


def _make_asset(db: Session, kind: str, n_files: int = 1) -> Asset:
    asset = Asset(
        kind=kind,
        name=f"Fixture {kind} {uuid.uuid4().hex[:6]}",
        storage_dir=f"assets/{kind}/test-{uuid.uuid4().hex[:8]}",
    )
    db.add(asset)
    db.commit()
    for i in range(n_files):
        stored = f"{asset.storage_dir}/{uuid.uuid4().hex}.png"
        (data_root() / stored).parent.mkdir(parents=True, exist_ok=True)
        (data_root() / stored).write_bytes(make_image((64, 48), (i * 60 % 250, 60, 200)))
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
    return asset


def _default_file(asset: Asset) -> AssetFile:
    return next((f for f in asset.files if f.is_default), asset.files[0])


def _payload(combinations, *, name="", base="the person", universal="", subject="unspecified"):
    return {
        "workflow_id": SWAP,
        "batch_name": name,
        "direction": "character_to_scenes",
        "settings": {
            "composition_prompt": base,
            "universal_instructions": universal,
            "subject": subject,
            "swap_mode": True,
            "steps": 5,
            "seed": "random",
        },
        "combinations": combinations,
    }


def _combos(scene_files, char_files):
    return [
        {"scene_asset_file_id": s.id, "character_asset_file_id": c.id}
        for s, c in zip(scene_files, char_files)
    ]


def test_build_effective_prompt_variants():
    # male appends the subject clause after the base + universal.
    assert (
        batch.build_effective_prompt("the person", "exactly one person", "male")
        == "the person. exactly one person. The person in the scene must be male"
    )
    # female.
    assert batch.build_effective_prompt("", "one person", "female") == (
        "one person. The person in the scene must be female"
    )
    # a user-typed trailing period does not double up.
    assert batch.build_effective_prompt(
        "the person", "exactly one person.", "unspecified"
    ) == "the person. exactly one person"
    # unspecified: no subject clause.
    assert batch.build_effective_prompt("the person", "one person", "unspecified") == (
        "the person. one person"
    )
    # empty base, only universal.
    assert batch.build_effective_prompt("", "one person", "unspecified") == "one person"
    # nothing at all.
    assert batch.build_effective_prompt("", "", "unspecified") == ""


def test_batch_character_to_scenes_creates_n_jobs():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(4)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 4)
    with TestClient(app) as client:
        res = client.post("/api/batches", json=_payload(combos, name="A across scenes"))
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["summary"]["total"] == 4
        batch_id = body["batch_id"]
        assert len({j["batch_id"] for j in body["jobs"]}) == 1
        assert all(j["batch_id"] == batch_id for j in body["jobs"])
        # One job per scene, each pairing the one character with a distinct scene.
        scene_ids = {
            j["inputs"]["scene_image"]["asset_file_id"] for j in body["jobs"]
        }
        char_ids = {
            j["inputs"]["character_1"]["asset_file_id"] for j in body["jobs"]
        }
        assert len(scene_ids) == 4
        assert char_ids == {_default_file(character).id}


def test_batch_scene_to_characters_creates_n_jobs():
    with SessionLocal() as db:
        scene = _make_asset(db, "scene")
        characters = [_make_asset(db, "character") for _ in range(3)]
        combos = _combos([_default_file(scene)] * 3, [_default_file(c) for c in characters])
    with TestClient(app) as client:
        payload = _payload(combos, name="Scene across chars")
        payload["direction"] = "scene_to_characters"
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["summary"]["total"] == 3
        scene_ids = {j["inputs"]["scene_image"]["asset_file_id"] for j in body["jobs"]}
        char_ids = {j["inputs"]["character_1"]["asset_file_id"] for j in body["jobs"]}
        assert scene_ids == {_default_file(scene).id}
        assert len(char_ids) == 3


def test_batch_records_exact_reference_ids():
    # A character with multiple references: the batch records the exact file the
    # caller chose (the 2nd reference, not the default), per job.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=3)
        scene = _make_asset(db, "scene")
        chosen = character.files[1]  # non-default
        combos = [
            {"scene_asset_file_id": _default_file(scene).id, "character_asset_file_id": chosen.id},
        ]
    with TestClient(app) as client:
        res = client.post("/api/batches", json=_payload(combos))
        assert res.status_code == 201, res.text
        job = res.json()["jobs"][0]
        assert job["inputs"]["character_1"]["asset_file_id"] == chosen.id
        assert job["inputs"]["scene_image"]["asset_file_id"] == _default_file(scene).id
        assert job["status"] == "pending"
        assert job["batch_id"] is not None
        assert job["batch_name"] == "Batch of 1 swaps"  # default name


def test_batch_applies_universal_instructions_and_subject_to_every_job():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(2)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 2)
    with TestClient(app) as client:
        res = client.post(
            "/api/batches",
            json=_payload(combos, base="the person", universal="exactly one person", subject="female"),
        )
        assert res.status_code == 201, res.text
        expected = "the person. exactly one person. The person in the scene must be female"
        for job in res.json()["jobs"]:
            assert job["inputs"]["composition_prompt"] == expected
            assert job["prompt"] == expected  # display text is the effective prompt


def test_batch_remove_combination_before_submit():
    # The client omits a combination; the server creates exactly the ones sent.
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(3)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 3)
    with TestClient(app) as client:
        res = client.post("/api/batches", json=_payload(combos[:2]))
        assert res.status_code == 201, res.text
        assert res.json()["summary"]["total"] == 2


def test_batch_rejects_wrong_kind_reference_atomically():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scene = _make_asset(db, "scene")
        # Pass a *character* file where a scene is expected.
        bad = [
            {"scene_asset_file_id": _default_file(character).id, "character_asset_file_id": _default_file(character).id},
        ]
        good = [
            {"scene_asset_file_id": _default_file(scene).id, "character_asset_file_id": _default_file(character).id},
        ]
    with TestClient(app) as client:
        res = client.post("/api/batches", json=_payload(bad + good))
        assert res.status_code == 422, res.text
        assert "not a scene" in res.json()["detail"]
        # Atomic: nothing was created.
        with SessionLocal() as db:
            assert db.query(Job).count() == 0


def test_batch_rejects_missing_reference():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scene = _make_asset(db, "scene")
        combos = [
            {"scene_asset_file_id": 999999, "character_asset_file_id": _default_file(character).id},
        ]
    with TestClient(app) as client:
        res = client.post("/api/batches", json=_payload(combos))
        assert res.status_code == 422, res.text
        assert "not found" in res.json()["detail"]
        with SessionLocal() as db:
            assert db.query(Job).count() == 0


def _mock_comfyui(monkeypatch, *, submit="p", submit_mock=None):
    monkeypatch.setattr(
        comfyui_client, "get_queue", AsyncMock(return_value={"running": [], "pending": []})
    )
    monkeypatch.setattr(comfyui_client, "upload_image", AsyncMock(return_value="sf_up.png"))
    if submit_mock is not None:
        monkeypatch.setattr(comfyui_client, "submit_prompt", submit_mock)
    else:
        monkeypatch.setattr(comfyui_client, "submit_prompt", AsyncMock(return_value=submit))


def test_batch_partial_failure_does_not_block_siblings(monkeypatch):
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(3)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 3)
    with TestClient(app) as client:
        res = client.post("/api/batches", json=_payload(combos))
        jobs = res.json()["jobs"]
    # Delete the file backing the middle job so only it fails at dispatch.
    doomed = jobs[1]
    with SessionLocal() as db:
        file_row = db.get(AssetFile, doomed["inputs"]["scene_image"]["asset_file_id"])
        db.delete(file_row)
        db.commit()

    _mock_comfyui(monkeypatch)
    asyncio.run(job_dispatcher._dispatch_cycle())

    with SessionLocal() as db:
        statuses = {}
        for job in jobs:
            row = db.query(Job).filter_by(client_id=job["client_id"]).first()
            statuses[job["client_id"]] = row.status
        assert statuses[doomed["client_id"]] == "failed"
        # The siblings still ran.
        assert statuses[jobs[0]["client_id"]] == "queued"
        assert statuses[jobs[2]["client_id"]] == "queued"


def test_batch_cancel_interrupts_not_terminal_only():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(2)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 2)
    with TestClient(app) as client:
        batch_id = client.post("/api/batches", json=_payload(combos)).json()["batch_id"]
        # Mark the first job completed, leave the second pending.
    with SessionLocal() as db:
        jobs = (
            db.query(Job).filter_by(batch_id=batch_id).order_by(Job.id).all()
        )
        from app.models.setting import utcnow

        jobs[0].status = "completed"
        jobs[0].finished_at = utcnow()
        db.commit()
    with TestClient(app) as client:
        res = client.post(f"/api/batches/{batch_id}/cancel")
        assert res.status_code == 200, res.text
        by_status = {j["client_id"]: j["status"] for j in res.json()["jobs"]}
        assert by_status[jobs[0].client_id] == "completed"  # untouched
        assert by_status[jobs[1].client_id] == "interrupted"  # was pending


def test_batch_remove_pending_keeps_completed():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(2)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 2)
    with TestClient(app) as client:
        batch_id = client.post("/api/batches", json=_payload(combos)).json()["batch_id"]
    with SessionLocal() as db:
        jobs = (
            db.query(Job).filter_by(batch_id=batch_id).order_by(Job.id).all()
        )
        from app.models.setting import utcnow

        jobs[0].status = "completed"
        jobs[0].finished_at = utcnow()
        db.commit()
        pending_id = jobs[1].id
    with TestClient(app) as client:
        res = client.delete(f"/api/batches/{batch_id}")
        assert res.status_code == 200, res.text
        remaining = [j["client_id"] for j in res.json()["jobs"]]
        assert jobs[0].client_id in remaining  # completed kept
        # The pending job is gone.
        with SessionLocal() as db:
            assert db.get(Job, pending_id) is None
            assert db.query(Job).filter_by(batch_id=batch_id).count() == 1


def test_batch_restart_does_not_duplicate(monkeypatch):
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(3)]
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 3)
    with TestClient(app) as client:
        batch_id = client.post("/api/batches", json=_payload(combos)).json()["batch_id"]

    calls = {"n": 0}

    async def fake_submit(url, workflow, client_id):
        calls["n"] += 1
        return f"p{calls['n']}"

    _mock_comfyui(monkeypatch, submit_mock=fake_submit)
    # Simulate restart: reconcile any interrupted dispatch, then dispatch.
    job_dispatcher.reconcile_interrupted()
    asyncio.run(job_dispatcher._dispatch_cycle())
    asyncio.run(job_dispatcher._dispatch_cycle())  # second pass: nothing pending

    with SessionLocal() as db:
        assert db.query(Job).filter_by(batch_id=batch_id).count() == 3
    assert calls["n"] == 3  # each job submitted exactly once


def test_batch_list_and_group_filter():
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scenes = [_make_asset(db, "scene") for _ in range(2)]
        other = _make_asset(db, "scene")
        combos = _combos([_default_file(s) for s in scenes], [_default_file(character)] * 2)
        other_combo = _combos([_default_file(other)], [_default_file(character)])
    with TestClient(app) as client:
        b1 = client.post("/api/batches", json=_payload(combos, name="batch one")).json()["batch_id"]
        b2 = client.post("/api/batches", json=_payload(other_combo, name="batch two")).json()["batch_id"]

        listed = client.get("/api/batches").json()
        names = {b["name"] for b in listed}
        assert names == {"batch one", "batch two"}
        one = next(b for b in listed if b["batch_id"] == b1)
        assert one["summary"]["total"] == 2

        # The detail endpoint returns the individual jobs.
        detail = client.get(f"/api/batches/{b1}").json()
        assert detail["summary"]["total"] == 2
        assert len(detail["jobs"]) == 2
        assert all(j["batch_id"] == b1 for j in detail["jobs"])

        # The jobs list endpoint can filter by batch.
        filtered = client.get(f"/api/jobs?batch_id={b1}").json()
        assert len(filtered) == 2
        assert all(j["batch_id"] == b1 for j in filtered)


def test_service_create_batch_uses_default_name_and_summary():
    # Exercise the service directly (not just the HTTP layer).
    with SessionLocal() as db:
        character = _make_asset(db, "character")
        scene = _make_asset(db, "scene")
        req = BatchCreateRequest(
            workflow_id=SWAP,
            batch_name="   ",
            direction="scene_to_characters",
            settings=BatchSettings(subject="male", universal_instructions="one person"),
            combinations=[
                BatchCombinationIn(
                    scene_asset_file_id=_default_file(scene).id,
                    character_asset_file_id=_default_file(character).id,
                )
            ],
        )
    with SessionLocal() as db:
        batch_id, name, jobs = asyncio.run(batch.create_batch(db, req))
    assert name == "Batch of 1 swaps"
    assert len(jobs) == 1
    assert jobs[0].batch_id == batch_id
    assert batch._summary(jobs) == {
        "total": 1, "completed": 0, "running": 0, "queued": 1, "canceled": 0, "failed": 0
    }
