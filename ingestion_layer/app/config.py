from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    redis_url: str
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    minio_bucket: str
    minio_secure: bool
    readability_threshold: float
    storage_prefix: str

    # Classifier (Claude)
    anthropic_api_key: str
    claude_model: str = "claude-opus-4-5"

    # Downstream verdict forwarding
    downstream_url: str | None = None

    model_config = {"env_file": ".env"}


settings = Settings()
