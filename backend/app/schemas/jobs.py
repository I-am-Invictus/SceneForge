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
# jobs that share a batch_id. The request names one "single" asset and a set of
# "many" assets together with the exact reference images the user included for
# each; the server expands the full cross-product of those references into one
# job per (scene reference, character reference) pair and enqueues each via the
# normal generation path. The client never sends pre-baked combinations, so the
# server is the single source of truth for which references get used — a batch
# can no longer silently collapse to just the default reference.

class BatchAssetSelection(BaseModel):
    # The asset to use on this side of the batch.
    asset_id: int
    # The exact reference image file ids (asset_files.id) to include. The client
    # sends every reference by default and lets the user narrow the set; the
    # server crosses these against the other side's references.
    ref_ids: list[int]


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
    # The single shared asset: the character in "character_to_scenes", the
    # scene in "scene_to_characters".
    single: BatchAssetSelection
    # The "many" side: the scenes in "character_to_scenes", the characters in
    # "scene_to_characters". Each carries its own included references.
    many: list[BatchAssetSelection]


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


# --- Generation History -----------------------------------------------------
# History is a read-only, filterable, paginated view over the `jobs` table.
# `HistoryEntry` is the lightweight row shown in the history grid; `HistoryPage`
# wraps a page of entries with server-side pagination metadata. `HistoryDetail`
# is the full `JobOut` plus the resolved source/character/scene references and
# the sampler/scheduler read from the pinned workflow template. Nothing here
# deletes or caps records.

class HistoryCardRef(BaseModel):
    # A reference shown on a history card. `role` is one of source/scene/
    # character; `name` is the asset name (only present for available refs).
    role: str
    name: str
    thumbnail_url: str | None = None


class HistoryEntry(BaseModel):
    client_id: str
    category: str
    status: str
    prompt: str | None = None
    created_at: datetime
    workflow_name: str
    workflow_version: int
    batch_id: str | None = None
    batch_name: str | None = None
    output_count: int
    # Representative image: first generated output, else a source reference.
    thumbnail_url: str | None = None
    # Source/character/scene assets the job used (available ones only).
    references: list[HistoryCardRef] = []


class HistoryPage(BaseModel):
    items: list[HistoryEntry]
    # Total matching the current filters. None on incremental pages (offset>0)
    # where the count is skipped; the client keeps the first page's total.
    total: int | None
    limit: int
    offset: int
    has_more: bool


class HistoryRef(BaseModel):
    # A resolved image reference from a job's inputs. A reference whose
    # asset/file has since been deleted is present with available=False so
    # history survives asset deletion without dropping the association.
    role: str  # "source" | "scene" | "character"
    asset_file_id: int
    asset_name: str | None = None
    kind: str | None = None
    thumbnail_url: str | None = None
    original_url: str | None = None
    width: int | None = None
    height: int | None = None
    available: bool


class HistoryDetail(JobOut):
    # Resolved source/character/scene references (see HistoryRef).
    references: list[HistoryRef] = []
    # Sampler/scheduler are baked into the workflow template, not the job row,
    # so they are read from the pinned version's template. None when the
    # template is no longer on disk (never fabricated).
    sampler: str | None = None
    scheduler: str | None = None
