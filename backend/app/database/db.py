from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


engine = create_engine(
    get_settings().database_url,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _enable_foreign_keys(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def migrate_legacy_columns(target_engine=None) -> None:
    """SQLite `create_all` never adds columns to existing tables, so apply
    small, idempotent ALTERs for columns added after the initial schema."""
    target_engine = target_engine or engine
    with target_engine.begin() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(assets)").fetchall()
        columns = {row[1] for row in rows}
        if not columns:  # table does not exist yet
            return
        if "description" not in columns:
            conn.exec_driver_sql("ALTER TABLE assets ADD COLUMN description TEXT")
        if "tags" not in columns:
            conn.exec_driver_sql("ALTER TABLE assets ADD COLUMN tags TEXT")

        job_rows = conn.exec_driver_sql("PRAGMA table_info(jobs)").fetchall()
        job_columns = {row[1] for row in job_rows}
        if job_columns:  # jobs table exists
            if "batch_id" not in job_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE jobs ADD COLUMN batch_id VARCHAR(64)"
                )
                conn.exec_driver_sql("CREATE INDEX ix_jobs_batch_id ON jobs (batch_id)")
            if "batch_name" not in job_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE jobs ADD COLUMN batch_name VARCHAR(200)"
                )
            if "cancel_requested" not in job_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE jobs ADD COLUMN cancel_requested BOOLEAN NOT NULL DEFAULT 0"
                )
            if "comfyui_input_files" not in job_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE jobs ADD COLUMN comfyui_input_files TEXT NOT NULL DEFAULT '[]'"
                )
            if "comfyui_cleaned" not in job_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE jobs ADD COLUMN comfyui_cleaned BOOLEAN NOT NULL DEFAULT 0"
                )
            if "comfyui_cleanup_attempts" not in job_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE jobs ADD COLUMN comfyui_cleanup_attempts INTEGER NOT NULL DEFAULT 0"
                )


def init_db() -> None:
    from app import models  # noqa: F401  (register models on the metadata)

    Base.metadata.create_all(engine)
    migrate_legacy_columns(engine)


def get_db():
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
