import asyncio
import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import app.config as config_mod
from app.comfyui import ComfyUIError, comfyui_client
from app.database.db import SessionLocal
from app.models import Asset, AssetFile, Job, JobOutput
from app.services import comfyui_cleanup, generation
from app.services.comfyui_cleanup import cleanup_job, sweep

from test_assets import data_root, make_image


def _fake_settings(monkeypatch, root: Path):
    fake = config_mod.Settings(sceneforge_comfyui_storage_root=str(root))
    monkeypatch.setattr(comfyui_cleanup, "get_settings", lambda: fake)
    return fake


def _comfy_dirs(root: Path) -> Path:
    for d in ("input", "output", "temp"):
        (root / d).mkdir(parents=True, exist_ok=True)
    return root


def _make_asset_file(db, data: bytes) -> AssetFile:
    asset = Asset(
        kind="scene",
        name=f"Fixture {uuid.uuid4().hex[:6]}",
        storage_dir=f"assets/scene/test-{uuid.uuid4().hex[:8]}",
    )
    db.add(asset)
    db.commit()
    stored = f"{asset.storage_dir}/{uuid.uuid4().hex}.png"
    (data_root() / stored).parent.mkdir(parents=True, exist_ok=True)
    (data_root() / stored).write_bytes(data)
    asset_file = AssetFile(
        asset_id=asset.id,
        display_name="fixture",
        stored_path=stored,
        thumbnail_path=f"thumbnails/scene/{uuid.uuid4().hex}.jpg",
        width=64,
        height=48,
        size_bytes=len(data),
        mime="image/png",
        is_default=True,
        sort_order=0,
    )
    db.add(asset_file)
    db.commit()
    return asset_file


def _make_terminal_job(status="completed", input_files=None, prompt_id=None, outputs=None):
    """outputs: list of (comfyui_filename, source_type, subfolder, stored_path)."""
    with SessionLocal() as db:
        job = Job(
            client_id=f"job-{uuid.uuid4().hex[:8]}",
            comfyui_prompt_id=prompt_id,
            workflow_id="qwen_person_swap_v1",
            workflow_version=1,
            workflow_name="Person Swap",
            category="character_swap",
            status=status,
            comfyui_input_files=json.dumps(input_files or []),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        job_id, cid = job.id, job.client_id
        for fname, stype, sub, stored in outputs or []:
            db.add(
                JobOutput(
                    job_id=job_id,
                    node_id="18",
                    comfyui_filename=fname,
                    subfolder=sub or "",
                    source_type=stype or "output",
                    stored_path=stored,
                    width=64,
                    height=48,
                    size_bytes=10,
                    mime="image/png",
                )
            )
        db.commit()
        return cid, job_id


def test_cleanup_removes_inputs_outputs_temp_and_history(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_in1.png").write_bytes(b"in")
    (root / "output" / "out1.png").write_bytes(b"out")
    (root / "temp" / "ausboss_a.png").write_bytes(b"ta")
    (root / "temp" / "ausboss_b.png").write_bytes(b"tb")
    history = {
        "outputs": {
            "18": {"images": [{"filename": "out1.png", "subfolder": "", "type": "output"}]},
            "17": {
                "a_images": [{"filename": "ausboss_a.png", "subfolder": "", "type": "temp"}],
                "b_images": [{"filename": "ausboss_b.png", "subfolder": "", "type": "temp"}],
            },
        }
    }
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value=history))
    cleared: dict = {}

    async def fake_clear(url, ids):
        cleared["ids"] = ids

    monkeypatch.setattr(comfyui_client, "clear_history", fake_clear)
    _cid, jid = _make_terminal_job(
        input_files=[{"name": "sf_in1.png", "subfolder": "", "asset_id": None}],
        prompt_id="pid1",
        outputs=[("out1.png", "output", "", "generated/x/out1.png")],
    )

    async def run():
        with SessionLocal() as db:
            return await cleanup_job(db, db.get(Job, jid), "http://comfy")

    assert asyncio.run(run()) is True
    assert not (root / "input" / "sf_in1.png").exists()
    assert not (root / "output" / "out1.png").exists()
    assert not (root / "temp" / "ausboss_a.png").exists()
    assert not (root / "temp" / "ausboss_b.png").exists()
    assert cleared["ids"] == ["pid1"]
    with SessionLocal() as db:
        assert db.get(Job, jid).comfyui_cleaned is True


def test_cleanup_preserves_output_without_stored_copy(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_in1.png").write_bytes(b"in")
    (root / "output" / "only_copy.png").write_bytes(b"keepme")
    (root / "temp" / "ausboss_a.png").write_bytes(b"ta")
    history = {
        "outputs": {
            "18": {"images": [{"filename": "only_copy.png", "subfolder": "", "type": "output"}]},
            "17": {"a_images": [{"filename": "ausboss_a.png", "subfolder": "", "type": "temp"}]},
        }
    }
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value=history))
    monkeypatch.setattr(comfyui_client, "clear_history", AsyncMock())
    _cid, jid = _make_terminal_job(
        input_files=[{"name": "sf_in1.png", "subfolder": "", "asset_id": None}],
        prompt_id="pid2",
        outputs=[],  # no persisted copy of the output
    )

    async def run():
        with SessionLocal() as db:
            return await cleanup_job(db, db.get(Job, jid), "http://comfy")

    assert asyncio.run(run()) is True
    assert not (root / "input" / "sf_in1.png").exists()
    assert not (root / "temp" / "ausboss_a.png").exists()
    assert (root / "output" / "only_copy.png").exists()  # the only copy is preserved


def test_cleanup_is_idempotent(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_in1.png").write_bytes(b"in")
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value={"outputs": {}}))
    monkeypatch.setattr(comfyui_client, "clear_history", AsyncMock())
    _cid, jid = _make_terminal_job(
        input_files=[{"name": "sf_in1.png", "subfolder": "", "asset_id": None}],
        prompt_id="pid3",
    )

    async def run():
        with SessionLocal() as db:
            first = await cleanup_job(db, db.get(Job, jid), "http://comfy")
            second = await cleanup_job(db, db.get(Job, jid), "http://comfy")
            return first, second

    first, second = asyncio.run(run())
    assert first is True and second is True


def test_sweep_skips_job_still_in_active_queue(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_active.png").write_bytes(b"in")
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value={"outputs": {}}))
    monkeypatch.setattr(comfyui_client, "clear_history", AsyncMock())
    _cid, jid = _make_terminal_job(
        status="interrupted",
        input_files=[{"name": "sf_active.png", "subfolder": "", "asset_id": None}],
        prompt_id="activepid",
    )

    async def run():
        with SessionLocal() as db:
            await sweep(db, "http://comfy", {"activepid"})

    asyncio.run(run())
    # This job's prompt is still in ComfyUI's live queue, so it must be skipped
    # (its file remains, it stays uncleaned) even if other jobs were cleaned.
    assert (root / "input" / "sf_active.png").exists()
    with SessionLocal() as db:
        assert db.get(Job, jid).comfyui_cleaned is False


def test_sweep_cleans_terminal_job(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_pid4.png").write_bytes(b"in")
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value={"outputs": {}}))
    monkeypatch.setattr(comfyui_client, "clear_history", AsyncMock())
    _cid, jid = _make_terminal_job(
        status="failed",
        input_files=[{"name": "sf_pid4.png", "subfolder": "", "asset_id": None}],
        prompt_id="pid4",
    )

    async def run():
        with SessionLocal() as db:
            return await sweep(db, "http://comfy", set())

    # The shared test DB may hold other terminal jobs awaiting cleanup, so only
    # assert this job was picked up and cleaned (not an exact total).
    assert asyncio.run(run()) >= 1
    assert not (root / "input" / "sf_pid4.png").exists()
    with SessionLocal() as db:
        assert db.get(Job, jid).comfyui_cleaned is True


def test_cleanup_ignores_unknown_types_and_manual_files(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_in1.png").write_bytes(b"in")
    (root / "output" / "manual.png").write_bytes(b"manual")  # not in this job's history
    (root / "output" / "weird.png").write_bytes(b"weird")  # unknown type in history
    history = {
        "outputs": {
            "9": {"images": [{"filename": "weird.png", "subfolder": "", "type": "weirdtype"}]}
        }
    }
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value=history))
    monkeypatch.setattr(comfyui_client, "clear_history", AsyncMock())
    _cid, jid = _make_terminal_job(
        input_files=[{"name": "sf_in1.png", "subfolder": "", "asset_id": None}],
        prompt_id="pid5",
    )

    async def run():
        with SessionLocal() as db:
            return await cleanup_job(db, db.get(Job, jid), "http://comfy")

    assert asyncio.run(run()) is True
    assert not (root / "input" / "sf_in1.png").exists()
    assert (root / "output" / "manual.png").exists()  # manual upload untouched
    assert (root / "output" / "weird.png").exists()  # unknown type untouched


def test_cleanup_deletes_asset_record_when_present(monkeypatch, tmp_path):
    root = _comfy_dirs(tmp_path)
    _fake_settings(monkeypatch, root)
    (root / "input" / "sf_in1.png").write_bytes(b"in")
    monkeypatch.setattr(comfyui_client, "get_history", AsyncMock(return_value={"outputs": {}}))
    monkeypatch.setattr(comfyui_client, "clear_history", AsyncMock())
    deleted_assets: list = []

    async def fake_delete_asset(url, asset_id):
        deleted_assets.append(asset_id)

    monkeypatch.setattr(comfyui_client, "delete_asset", fake_delete_asset)
    _cid, jid = _make_terminal_job(
        input_files=[{"name": "sf_in1.png", "subfolder": "", "asset_id": "asset-uuid-1"}],
        prompt_id="pid6",
    )

    async def run():
        with SessionLocal() as db:
            return await cleanup_job(db, db.get(Job, jid), "http://comfy")

    assert asyncio.run(run()) is True
    assert not (root / "input" / "sf_in1.png").exists()
    assert deleted_assets == ["asset-uuid-1"]


def test_dispatch_tracks_input_files(monkeypatch):
    names = iter(["sf_a.png", "sf_b.png"])
    monkeypatch.setattr(
        comfyui_client,
        "upload_image",
        AsyncMock(side_effect=lambda url, name, data, ct: (next(names), None)),
    )
    monkeypatch.setattr(comfyui_client, "submit_prompt", AsyncMock(return_value="p"))

    async def run():
        with SessionLocal() as db:
            scene = _make_asset_file(db, make_image())
            character = _make_asset_file(db, make_image((64, 48), (9, 9, 9)))
            job = await generation.submit_generation(
                db,
                "qwen_person_swap_v1",
                {
                    "scene_image": {"asset_file_id": scene.id},
                    "character_1": {"asset_file_id": character.id},
                    "composition_prompt": "the person",
                    "swap_mode": "true",
                },
            )
            job = await generation.dispatch_job(db, job)
            db.refresh(job)
            return job

    job = asyncio.run(run())
    assert job.status == "queued"
    tracked = json.loads(job.comfyui_input_files)
    assert [rec["name"] for rec in tracked] == ["sf_a.png", "sf_b.png"]


def test_dispatch_untracks_on_upload_failure(monkeypatch):
    async def boom(url, name, data, ct):
        raise ComfyUIError("upload failed")

    monkeypatch.setattr(comfyui_client, "upload_image", boom)

    async def run():
        with SessionLocal() as db:
            scene = _make_asset_file(db, make_image())
            character = _make_asset_file(db, make_image((64, 48), (9, 9, 9)))
            job = await generation.submit_generation(
                db,
                "qwen_person_swap_v1",
                {
                    "scene_image": {"asset_file_id": scene.id},
                    "character_1": {"asset_file_id": character.id},
                    "composition_prompt": "the person",
                    "swap_mode": "true",
                },
            )
            job = await generation.dispatch_job(db, job)
            db.refresh(job)
            return job

    job = asyncio.run(run())
    assert job.status == "failed"
    assert json.loads(job.comfyui_input_files) == []  # nothing left tracked
