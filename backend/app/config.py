from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = ROOT_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE), extra="ignore")

    sceneforge_host: str = "0.0.0.0"
    sceneforge_port: int = 8080
    comfyui_http_url: str = "http://127.0.0.1:8188"
    comfyui_ws_url: str = "ws://127.0.0.1:8188/ws"
    sceneforge_data_dir: str = "/var/lib/sceneforge"
    jpeg_quality: int = 85
    thumb_max_dim: int = 320
    # Developer mode unlocks the hidden "Developer Options" UI (notably the
    # application-data reset). Off by default; enable with SCENEFORGE_DEV_MODE=1.
    sceneforge_dev_mode: bool = False
    # Hard cap on how many jobs a single batch may create. A batch that would
    # expand to more combinations than this is **rejected** (never truncated)
    # with a clear message telling the user to narrow the selection.
    sceneforge_max_batch_jobs: int = 500
    # Filesystem root of the co-located ComfyUI install (the directory that
    # contains ``input/``, ``output/`` and ``temp/``). When set, SceneForge
    # deletes its own uploaded/generated/temporary files from these dirs once a
    # job is terminal and safely retrieved, so they don't accumulate in
    # ComfyUI. When unset, file deletion is skipped (history is still cleared
    # over the API). ComfyUI's HTTP API in the deployed version does not expose
    # file deletion, so this path is required for the file half of cleanup.
    sceneforge_comfyui_storage_root: str | None = None

    @property
    def data_dirs(self) -> dict[str, Path]:
        base = Path(self.sceneforge_data_dir)
        return {
            "base": base,
            "database": base / "database",
            "assets": base / "assets",
            "characters": base / "assets" / "characters",
            "scenes": base / "assets" / "scenes",
            "thumbnails": base / "thumbnails",
            "generated": base / "generated",
            "workflows": base / "workflows",
            "temporary": base / "temporary",
            "backups": base / "backups",
            "logs": base / "logs",
        }

    def ensure_data_dirs(self) -> None:
        for path in self.data_dirs.values():
            path.mkdir(parents=True, exist_ok=True)

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dirs['database'] / 'sceneforge.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
