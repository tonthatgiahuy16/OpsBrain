from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """OpsBrain Application Configuration Settings."""

    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"
    SQLALCHEMY_ECHO: bool = False

    # API Server
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8000
    API_MAX_REQUEST_BYTES: int = 1_048_576

    # PostgreSQL runtime and migration connections
    DATABASE_URL: str = (
        "postgresql+asyncpg://opsbrain_app:"
        "opsbrain_app_password@localhost:5432/opsbrain"
    )
    MIGRATION_DATABASE_URL: str = (
        "postgresql+asyncpg://opsbrain_owner:"
        "opsbrain_owner_password@localhost:5432/opsbrain"
    )
    WORKER_DATABASE_URL: str | None = None

    # Ollama Local Configuration (Milestone 2+)
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_EMBED_MODEL: str = "nomic-embed-text"
    OLLAMA_LLM_MODEL: str = "qwen2.5:7b"
    OLLAMA_VERIFIER_TIMEOUT_SECONDS: float = 240.0
    OLLAMA_GENERATION_TIMEOUT_SECONDS: float = 300.0
    OLLAMA_GENERATION_NUM_PREDICT: int = 400
    OLLAMA_MAX_CONCURRENT_REQUESTS: int = 2
    OLLAMA_READINESS_TIMEOUT_SECONDS: float = 2.0
    OLLAMA_EMBED_RETRY_ATTEMPTS: int = 2
    OLLAMA_RETRY_BACKOFF_SECONDS: float = 0.5

    # Development-only opaque token -> principal UUID mapping for the minimal
    # query endpoint. Keep this in local environment configuration, never Git.
    LOCAL_QUERY_TOKEN_MAP_JSON: str = "{}"
    QUERY_MIN_VECTOR_SCORE: float = 0.25
    # Opt in to one focused retry when a multi-part plan refuses a single part.
    ANSWER_PLAN_APPEAL_ENABLED: bool = False
    # Disable to roll back to the v3 planner and its supported flag.
    ANSWER_PLAN_V4_ENABLED: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
