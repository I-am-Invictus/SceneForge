import test_assets  # noqa: F401  (sets SCENEFORGE_DATA_DIR before app import)
from test_assets import data_root, make_image  # noqa: E402

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.comfyui import ComfyUIError, comfyui_client  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Asset, AssetFile, Job  # noqa: E402
from app.services import batch  # noqa: E402
from app.services import dispatcher as dispatcher_module  # noqa: E402
from app.schemas.jobs import BatchAssetSelection, BatchCreateRequest, BatchSettings  # noqa: E402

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


def _payload(
    direction,
    single_asset,
    single_refs,
    many_assets,
    *,
    name="",
    base="the person",
    universal="",
    subject="unspecified",
):
    """Build a batch request from assets + which of their refs to include.

    ``single_refs`` / each ``many_assets`` entry's ref list may be ``None`` to
    mean "all of that asset's references".
    """
    def _ids(asset, refs):
        return [f.id for f in asset.files] if refs is None else refs

    return {
        "workflow_id": SWAP,
        "batch_name": name,
        "direction": direction,
        "settings": {
            "composition_prompt": base,
            "universal_instructions": universal,
            "subject": subject,
            "swap_mode": True,
            "steps": 5,
            "seed": "random",
        },
        "single": {"asset_id": single_asset.id, "ref_ids": _ids(single_asset, single_refs)},
        "many": [
            {"asset_id": a.id, "ref_ids": _ids(a, r)} for a, r in many_assets
        ],
    }


def _pairs(jobs):
    return {
        (
            j["inputs"]["scene_image"]["asset_file_id"],
            j["inputs"]["character_1"]["asset_file_id"],
        )
        for j in jobs
    }


def _mock_comfyui(monkeypatch, *, submit="p", submit_mock=None):
    monkeypatch.setattr(
        comfyui_client, "get_queue", AsyncMock(return_value={"running": [], "pending": []})
    )
    monkeypatch.setattr(
        comfyui_client, "upload_image", AsyncMock(return_value=("sf_up.png", None))
    )
    if submit_mock is not None:
        monkeypatch.setattr(comfyui_client, "submit_prompt", submit_mock)
    else:
        monkeypatch.setattr(comfyui_client, "submit_prompt", AsyncMock(return_value=submit))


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


def test_character_to_scenes_expands_all_references():
    # 3 character refs against two scenes (2 and 3 refs) -> 3 x (2 + 3) = 15 jobs,
    # exactly the full cross-product — not just the default references.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=3)
        scene1 = _make_asset(db, "scene", n_files=2)
        scene2 = _make_asset(db, "scene", n_files=3)
        payload = _payload(
            "character_to_scenes", character, None, [(scene1, None), (scene2, None)]
        )
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["summary"]["total"] == 15
        batch_id = body["batch_id"]
        assert len({j["batch_id"] for j in body["jobs"]}) == 1
        assert all(j["batch_id"] == batch_id for j in body["jobs"])
        # Every (scene ref, character ref) pair is present exactly once.
        expected = {
            (s.id, c.id)
            for s in scene1.files + scene2.files
            for c in character.files
        }
        assert _pairs(body["jobs"]) == expected
        # Per-scene split: scene1 -> 3x2=6, scene2 -> 3x3=9.
        scene1_ids = {f.id for f in scene1.files}
        assert sum(
            1 for j in body["jobs"]
            if j["inputs"]["scene_image"]["asset_file_id"] in scene1_ids
        ) == 6


def test_scene_to_characters_expands_all_references():
    # 3 scene refs against two characters (2 and 4 refs) -> 3 x (2 + 4) = 18 jobs.
    with SessionLocal() as db:
        scene = _make_asset(db, "scene", n_files=3)
        char1 = _make_asset(db, "character", n_files=2)
        char2 = _make_asset(db, "character", n_files=4)
        payload = _payload("scene_to_characters", scene, None, [(char1, None), (char2, None)])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["summary"]["total"] == 18
        expected = {
            (s.id, c.id) for s in scene.files for c in char1.files + char2.files
        }
        assert _pairs(body["jobs"]) == expected


def test_character_to_scenes_twelve_jobs():
    # The task's headline case: 1 character (3 refs) vs 2 scenes (2 refs each)
    # -> 3 x (2 + 2) = 12 jobs.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=3)
        scenes = [_make_asset(db, "scene", n_files=2) for _ in range(2)]
        payload = _payload("character_to_scenes", character, None, [(s, None) for s in scenes])
    with TestClient(app) as client:
        body = client.post("/api/batches", json=payload).json()
    assert body["summary"]["total"] == 12


def test_scene_to_characters_twelve_jobs():
    # The task's headline case: 1 scene (3 refs) vs 2 characters (2 refs each)
    # -> 3 x (2 + 2) = 12 jobs.
    with SessionLocal() as db:
        scene = _make_asset(db, "scene", n_files=3)
        characters = [_make_asset(db, "character", n_files=2) for _ in range(2)]
        payload = _payload(
            "scene_to_characters", scene, None, [(c, None) for c in characters]
        )
    with TestClient(app) as client:
        body = client.post("/api/batches", json=payload).json()
    assert body["summary"]["total"] == 12


def test_batch_excludes_unselected_references():
    # Narrowing the selection changes the count: include only 2 of 3 character
    # refs and only 1 of 2 scene refs -> 2 x 1 = 2 jobs.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=3)
        scene = _make_asset(db, "scene", n_files=2)
        char_refs = [character.files[0].id, character.files[1].id]
        scene_refs = [scene.files[1].id]  # the non-default one
        payload = _payload("character_to_scenes", character, char_refs, [(scene, scene_refs)])
    with TestClient(app) as client:
        body = client.post("/api/batches", json=payload).json()
        assert body["summary"]["total"] == 2
        assert _pairs(body["jobs"]) == {
            (scene.files[1].id, character.files[0].id),
            (scene.files[1].id, character.files[1].id),
        }


def test_batch_uses_selected_non_default_reference():
    # Selecting a non-default character reference must use it, not the default.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=3)
        scene = _make_asset(db, "scene", n_files=1)
        chosen = character.files[1]  # non-default
        payload = _payload("character_to_scenes", character, [chosen.id], [(scene, None)])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 201, res.text
        job = res.json()["jobs"][0]
        assert job["inputs"]["character_1"]["asset_file_id"] == chosen.id
        assert job["inputs"]["scene_image"]["asset_file_id"] == scene.files[0].id
        assert job["status"] == "pending"
        assert job["batch_id"] is not None


def test_batch_applies_universal_instructions_and_subject_to_every_job():
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scenes = [_make_asset(db, "scene", n_files=2) for _ in range(2)]
        payload = _payload(
            "character_to_scenes",
            character,
            None,
            [(s, None) for s in scenes],
            base="the person",
            universal="exactly one person",
            subject="female",
        )
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 201, res.text
        jobs = res.json()["jobs"]
        assert len(jobs) == 4  # 1 char ref x (2 + 2)
        expected = "the person. exactly one person. The person in the scene must be female"
        for job in jobs:
            assert job["inputs"]["composition_prompt"] == expected
            assert job["prompt"] == expected


def test_batch_rejects_wrong_kind_reference_atomically():
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        # character_to_scenes expects scenes on the many side; pass a character.
        payload = _payload("character_to_scenes", character, None, [(character, None)])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 422, res.text
        assert "not a scene" in res.json()["detail"]
        with SessionLocal() as db:
            assert db.query(Job).count() == 0


def test_batch_rejects_missing_reference():
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scene = _make_asset(db, "scene", n_files=1)
        payload = _payload("character_to_scenes", character, None, [(scene, [999999])])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 422, res.text
        assert "not found" in res.json()["detail"]
        with SessionLocal() as db:
            assert db.query(Job).count() == 0


def test_batch_rejects_empty_asset_naming_it():
    # An asset with no included references is a hard error that names the asset
    # (it must not silently contribute 0 jobs), and no jobs are created.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scene = _make_asset(db, "scene", n_files=1)
        payload = _payload("character_to_scenes", character, None, [(scene, [])])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        assert res.status_code == 422, res.text
        detail = res.json()["detail"]
        assert "no reference images" in detail
        assert scene.name in detail
        with SessionLocal() as db:
            assert db.query(Job).count() == 0


def test_batch_max_size_safeguard_rejects_never_truncates(monkeypatch):
    # A batch larger than the configured cap is rejected (never truncated).
    monkeypatch.setattr(get_settings(), "sceneforge_max_batch_jobs", 5)
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=3)
        scene = _make_asset(db, "scene", n_files=3)
        payload = _payload("character_to_scenes", character, None, [(scene, None)])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
    assert res.status_code == 422, res.text
    assert "exceeds the limit" in res.json()["detail"]
    with SessionLocal() as db:
        assert db.query(Job).count() == 0


def test_batch_partial_failure_does_not_block_siblings(monkeypatch):
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scenes = [_make_asset(db, "scene", n_files=1) for _ in range(3)]
        payload = _payload("character_to_scenes", character, None, [(s, None) for s in scenes])
    with TestClient(app) as client:
        res = client.post("/api/batches", json=payload)
        jobs = res.json()["jobs"]
        assert len(jobs) == 3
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
        assert statuses[jobs[0]["client_id"]] == "queued"
        assert statuses[jobs[2]["client_id"]] == "queued"


def test_batch_cancel_interrupts_not_terminal_only():
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scenes = [_make_asset(db, "scene", n_files=1) for _ in range(2)]
        payload = _payload("character_to_scenes", character, None, [(s, None) for s in scenes])
    with TestClient(app) as client:
        batch_id = client.post("/api/batches", json=payload).json()["batch_id"]
    with SessionLocal() as db:
        jobs = db.query(Job).filter_by(batch_id=batch_id).order_by(Job.id).all()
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
        character = _make_asset(db, "character", n_files=1)
        scenes = [_make_asset(db, "scene", n_files=1) for _ in range(2)]
        payload = _payload("character_to_scenes", character, None, [(s, None) for s in scenes])
    with TestClient(app) as client:
        batch_id = client.post("/api/batches", json=payload).json()["batch_id"]
    with SessionLocal() as db:
        jobs = db.query(Job).filter_by(batch_id=batch_id).order_by(Job.id).all()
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
        with SessionLocal() as db:
            assert db.get(Job, pending_id) is None
            assert db.query(Job).filter_by(batch_id=batch_id).count() == 1


def test_batch_restart_does_not_duplicate(monkeypatch):
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scenes = [_make_asset(db, "scene", n_files=1) for _ in range(3)]
        payload = _payload("character_to_scenes", character, None, [(s, None) for s in scenes])
    with TestClient(app) as client:
        batch_id = client.post("/api/batches", json=payload).json()["batch_id"]

    calls = {"n": 0}

    async def fake_submit(url, workflow, client_id):
        calls["n"] += 1
        return f"p{calls['n']}"

    _mock_comfyui(monkeypatch, submit_mock=fake_submit)
    job_dispatcher.reconcile_interrupted()
    asyncio.run(job_dispatcher._dispatch_cycle())
    asyncio.run(job_dispatcher._dispatch_cycle())  # second pass: nothing pending

    with SessionLocal() as db:
        assert db.query(Job).filter_by(batch_id=batch_id).count() == 3
    assert calls["n"] == 3  # each job submitted exactly once


def test_batch_list_and_group_filter():
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=1)
        scene1 = _make_asset(db, "scene", n_files=1)
        scene2 = _make_asset(db, "scene", n_files=2)
        p1 = _payload("character_to_scenes", character, None, [(scene1, None)], name="batch one")
        p2 = _payload("character_to_scenes", character, None, [(scene2, None)], name="batch two")
    with TestClient(app) as client:
        b1 = client.post("/api/batches", json=p1).json()["batch_id"]
        b2 = client.post("/api/batches", json=p2).json()["batch_id"]

        listed = client.get("/api/batches").json()
        names = {b["name"] for b in listed}
        assert names == {"batch one", "batch two"}
        one = next(b for b in listed if b["batch_id"] == b1)
        assert one["summary"]["total"] == 1
        two = next(b for b in listed if b["batch_id"] == b2)
        assert two["summary"]["total"] == 2

        detail = client.get(f"/api/batches/{b1}").json()
        assert detail["summary"]["total"] == 1
        assert len(detail["jobs"]) == 1

        filtered = client.get(f"/api/jobs?batch_id={b1}").json()
        assert len(filtered) == 1
        assert all(j["batch_id"] == b1 for j in filtered)


def test_list_batches_limits_to_25_newest_by_creation_timestamp():
    """The batch history returns exactly the newest 25 batches, ranked by batch
    *creation time* (the earliest job's created_at), newest first — not by job
    id. Older batches are never deleted and remain accessible."""
    from datetime import timedelta

    from app.models.setting import utcnow

    base = utcnow()
    n = 30
    with SessionLocal() as db:
        for i in range(n):
            # Insert in id order 0..n-1, but assign created_at in the OPPOSITE
            # order (job 0 = newest, job n-1 = oldest) so a correct
            # created_at ranking differs from a naive id-desc ranking.
            db.add(
                Job(
                    client_id=f"client-bh-{i}",
                    workflow_id=SWAP,
                    workflow_name="Qwen Person Swap",
                    category="character_swap",
                    batch_id=f"batch-{i}",
                    batch_name=f"B{i}",
                    status="completed",
                    created_at=base - timedelta(seconds=i),
                )
            )
        db.commit()

    with SessionLocal() as db:
        ids = [bid for bid, _ in batch.list_batches(db)]  # default limit 25
        assert len(ids) == 25
        # Newest-by-created_at first: batch-0 (newest) .. batch-24.
        assert ids == [f"batch-{i}" for i in range(25)]
        # batch-29 has the HIGHEST id but the OLDEST created_at, so it must be
        # excluded — proving the ordering is by created_at, not by id.
        assert "batch-29" not in ids
        assert "batch-0" in ids
        # A smaller limit also ranks by created_at.
        assert [bid for bid, _ in batch.list_batches(db, limit=10)] == [
            f"batch-{i}" for i in range(10)
        ]
        # Nothing was deleted: all 30 batch jobs remain in the DB.
        assert db.query(Job).filter(Job.batch_id.isnot(None)).count() == n

    # An excluded (older) batch is still fully accessible via the existing
    # job/history mechanisms.
    with TestClient(app) as client:
        detail = client.get("/api/batches/batch-29")
        assert detail.status_code == 200, detail.text
        assert detail.json()["summary"]["total"] == 1
        jobs = client.get("/api/jobs?batch_id=batch-29").json()
        assert len(jobs) == 1
        assert jobs[0]["batch_id"] == "batch-29"


def test_service_create_batch_expands_and_uses_default_name():
    # Exercise the service directly: 3 scene refs x 2 character refs = 6 jobs.
    with SessionLocal() as db:
        character = _make_asset(db, "character", n_files=2)
        scene = _make_asset(db, "scene", n_files=3)
        req = BatchCreateRequest(
            workflow_id=SWAP,
            batch_name="   ",
            direction="scene_to_characters",
            settings=BatchSettings(subject="male", universal_instructions="one person"),
            single=BatchAssetSelection(
                asset_id=scene.id, ref_ids=[f.id for f in scene.files]
            ),
            many=[
                BatchAssetSelection(
                    asset_id=character.id, ref_ids=[f.id for f in character.files]
                )
            ],
        )
    with SessionLocal() as db:
        batch_id, name, jobs = asyncio.run(batch.create_batch(db, req))
    assert name == "Batch of 6 swaps"
    assert len(jobs) == 6
    assert jobs[0].batch_id == batch_id
    assert batch._summary(jobs) == {
        "total": 6, "completed": 0, "running": 0, "queued": 6, "canceled": 0, "failed": 0
    }
