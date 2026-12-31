"""All settings of the edge app. Values come from edge/.env (see .env.example)."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

EDGE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=EDGE_DIR / ".env", extra="ignore")

    device_id: str = "edge-01"
    data_dir: Path = EDGE_DIR / "data"
    ml_command: str = "python ml/simulate_session.py"

    ai_enabled: bool = False
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:1.7b"
    ai_timeout_seconds: int = 180

    fog_url: str = ""
    fog_device_key: str = ""
    fog_ca_file: str = "certs/ca.crt"
    heartbeat_seconds: int = 10
    keep_days: int = 30


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
(settings.data_dir / "sessions").mkdir(exist_ok=True)
