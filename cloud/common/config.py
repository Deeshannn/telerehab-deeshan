"""Settings of all cloud services. On AWS the values come from the ECS task and Secrets Manager."""
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "telerehab"
    db_user: str = "telerehab"
    db_password: str
    db_sslmode: str = "prefer"  # "require" on AWS
    jwt_secret: str
    token_hours: int = 8


settings = Settings()
