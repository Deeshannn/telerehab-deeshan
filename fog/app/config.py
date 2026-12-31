"""Settings of the fog node. Values come from environment variables (fog/.env)."""
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    hospital_code: str = "PGH"
    database_url: str = "postgresql://fog:fog@localhost:5432/fog"
    console_user: str = "admin"
    console_password: str

    late_after_seconds: int = 25
    offline_after_seconds: int = 60

    cloud_url: str = ""
    cloud_fog_id: str = ""
    cloud_key: str = ""
    cloud_poll_seconds: int = 10


settings = Settings()
