from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas import JobError  # noqa: F401 (re-export convenience)


class WorkflowInputOut(BaseModel):
    type: str
    required: bool
    default: object = None
    auto: str | None = None


class WorkflowOut(BaseModel):
    id: str
    name: str
    description: str
    category: str
    version: int
    active_version: int | None = None
    enabled: bool
    inputs: dict[str, WorkflowInputOut] = {}
    outputs: dict[str, list[dict]] = {}


class WorkflowVersionOut(BaseModel):
    id: str
    version: int
    is_active: bool
    inputs: dict[str, WorkflowInputOut] = {}
    outputs: dict[str, list[dict]] = {}


class WorkflowTestResult(BaseModel):
    id: str
    ok: bool
    connectivity: dict | None
    issues: list[str]
    version: int | None = None
    warnings: list[str] = []
    submitted: bool = False
    job_client_id: str | None = None


class WorkflowPatch(BaseModel):
    enabled: bool | None = None
    name: str | None = None
    description: str | None = None


class WorkflowUpload(BaseModel):
    id: str
    name: str
    category: str
    description: str = ""
    workflow: dict
    inputs: dict[str, dict] = {}
    outputs: dict[str, list[dict]] = {}


class WorkflowVersionUpload(BaseModel):
    workflow: dict
    inputs: dict[str, dict] = {}
    outputs: dict[str, list[dict]] = {}


class WorkflowMappings(BaseModel):
    inputs: dict[str, dict] = {}
    outputs: dict[str, list[dict]] = {}


class WorkflowTestRequest(BaseModel):
    version: int | None = None
    test_inputs: dict = {}


class JobOutputOut(BaseModel):
    id: int
    node_id: str
    comfyui_filename: str
    width: int | None
    height: int | None
    size_bytes: int | None
    thumbnail_url: str
    original_url: str


class JobOut(BaseModel):
    client_id: str
    comfyui_prompt_id: str | None
    workflow_id: str
    workflow_name: str
    workflow_version: int
    category: str
    status: str
    progress: float
    prompt: str | None
    error: str | None
    inputs: dict = {}
    batch_id: str | None = None
    batch_name: str | None = None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    outputs: list[JobOutputOut] = []


class GenerateRequest(BaseModel):
    inputs: dict = {}


class JobOutputMove(BaseModel):
    folder: Literal["character", "scene"]


class JobOutputAddReference(BaseModel):
    kind: Literal["character", "scene"]
    asset_id: int
    make_default: bool = False


# --- Batch generation -------------------------------------------------------
# A batch is not a new engine: it is a set of ordinary, independently-queued
# jobs that share a batch_id. The request lists one (character, scene)
# combination per resulting job; the server validates them all and enqueues
# each via the normal generation path.

class BatchCombinationIn(BaseModel):
    # The exact reference image used for this job (asset_files.id), so the
    # batch never silently substitutes a different reference.
    scene_asset_file_id: int
    character_asset_file_id: int


class BatchSettings(BaseModel):
    # Base "who to replace" / main instruction, shared by every job in the batch.
    composition_prompt: str = ""
    # Universal reference instructions applied to every job (see
    # build_effective_prompt). Kept separate from the base prompt so they are
    # appended, never overwriting character/scene-specific text.
    universal_instructions: str = ""
    # Optional subject of the person in the scene.
    subject: Literal["male", "female", "unspecified"] = "unspecified"
    swap_mode: bool = True
    steps: int = 25
    seed: str | int = "random"


class BatchCreateRequest(BaseModel):
    workflow_id: str
    batch_name: str = ""
    direction: Literal["character_to_scenes", "scene_to_characters"]
    settings: BatchSettings
    combinations: list[BatchCombinationIn]


class BatchSummary(BaseModel):
    total: int
    completed: int
    running: int
    queued: int
    canceled: int
    failed: int


class BatchOut(BaseModel):
    batch_id: str
    name: str
    category: str
    workflow_id: str
    created_at: datetime
    # Derived from the jobs' actual states: queued / running / canceling /
    # completed / partially_completed / canceled / failed.
    status: str
    summary: BatchSummary
    jobs: list[JobOut] = []
