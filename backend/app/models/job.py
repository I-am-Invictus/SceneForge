from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.db import Base
from app.models.setting import utcnow

# Lifecycle:
#   pending      created and persisted; waiting for the dispatcher to send it
#                to ComfyUI (this is SceneForge's own queue; survives restarts)
#   dispatching  the dispatcher is mid-submission (upload + POST /prompt); a
#                crash here is reconciled on startup so the job never runs twice
#   queued       submitted to ComfyUI (has comfyui_prompt_id); waiting in
#                ComfyUI's own FIFO queue
#   running      ComfyUI is executing the prompt
#   completed / failed / interrupted  terminal
JOB_STATUSES = (
    "pending",
    "dispatching",
    "queued",
    "running",
    "completed",
    "failed",
    "interrupted",
)
# Non-terminal states the dispatcher/monitor act on.
ACTIVE_STATUSES = ("pending", "dispatching", "queued", "running")
TERMINAL_STATUSES = ("completed", "failed", "interrupted")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    comfyui_prompt_id: Mapped[str | None] = mapped_column(String(64), index=True)
    workflow_id: Mapped[str] = mapped_column(String(100), index=True)
    workflow_version: Mapped[int] = mapped_column(Integer, default=1)
    workflow_name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40))
    # Optional batch grouping: jobs created together by the batch feature share
    # a ``batch_id`` (and display ``batch_name``) so they can be tracked as one.
    # A job with no batch is a normal single generation.
    batch_id: Mapped[str | None] = mapped_column(String(64), index=True)
    batch_name: Mapped[str | None] = mapped_column(String(200))
    # Set when a batch cancellation is requested. Durable (survives restarts) so
    # the dispatcher will never dispatch a ``pending`` job in a canceled batch,
    # and startup recovery can finalize any that were left waiting. A job with no
    # batch is never cancel-requested this way (individual cancels just interrupt
    # it directly).
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # The ComfyUI input-file names this job uploaded (a JSON list of the exact
    # names ComfyUI stored them under). Tracked explicitly — not inferred from a
    # filename pattern — so cleanup deletes exactly the copies SceneForge made.
    # Empty ("[]") for jobs that never dispatched, or created before tracking.
    comfyui_input_files: Mapped[str] = mapped_column(Text, default="[]")
    # Set once this (terminal) job's ComfyUI artifacts — uploaded input copies,
    # safely-retrieved generated outputs, intermediate temp files, and its
    # history entry — have been cleaned up. The periodic sweep only acts on
    # jobs where this is still false, so cleanup runs exactly once per job.
    comfyui_cleaned: Mapped[bool] = mapped_column(Boolean, default=False)
    # How many times the cleanup sweep has tried this job. Bounds retries so a
    # persistently-failing cleanup (e.g. a locked file) is eventually given up
    # on and logged, rather than retried on every sweep forever.
    comfyui_cleanup_attempts: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    prompt: Mapped[str | None] = mapped_column(Text)
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    outputs: Mapped[list["JobOutput"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobOutput(Base):
    __tablename__ = "job_outputs"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[str] = mapped_column(String(32))
    comfyui_filename: Mapped[str] = mapped_column(String(512))
    subfolder: Mapped[str] = mapped_column(String(512), default="")
    source_type: Mapped[str] = mapped_column(String(16), default="output")
    stored_path: Mapped[str | None] = mapped_column(String(512))
    thumbnail_path: Mapped[str | None] = mapped_column(String(512))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    mime: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    job: Mapped[Job] = relationship(back_populates="outputs")
