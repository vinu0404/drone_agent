"""Typed application settings, loaded once from the environment and validated at startup."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = Field(default="dev", description="dev | test | prod")
    log_level: str = "INFO"
    log_format: str = Field(default="pretty", description="pretty | json")

    database_url: str = "postgresql+psycopg://drone:drone@localhost:5433/drone"
    db_pool_size: int = 10
    db_connect_timeout_s: int = 5

    # OpenAI (LLM + embeddings). The key is optional so rules, tracking and search
    # still work without it; LLM features then return LLM_UNAVAILABLE.
    openai_api_key: SecretStr | None = None
    openai_llm_model: str = "gpt-5.6-luna"
    openai_embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    llm_timeout_s: float = 60.0
    embedding_timeout_s: float = 30.0
    llm_max_retries: int = 3

    # Vision-language model for on-demand frame questions (OpenAI-compatible endpoint).
    # Empty base URL means "use the OpenAI API with openai_llm_model".
    vlm_base_url: str = ""
    vlm_model: str = ""
    vlm_api_key: SecretStr | None = None
    vlm_timeout_s: float = 60.0

    # Site, rules and data
    site_config_path: Path = Path("config/site.yaml")
    rules_path: Path = Path("config/rules.yaml")
    data_dir: Path = Path("data")

    # Pipeline
    embed_batch_size: int = Field(default=64, ge=1, le=2048)
    text_track_max_gap_s: int = Field(default=300, ge=1)

    # Agent (bounded context, ADR-006)
    agent_max_tool_calls: int = Field(default=8, ge=1, le=30)
    agent_tool_result_limit: int = Field(default=20, ge=1, le=100)
    agent_history_max_tokens: int = Field(default=6000, ge=500)

    # Summaries
    summary_window_s: int = Field(default=60, ge=10)

    # Public deployment
    seed_demo_data: bool = False  # load the demo patrol + video missions at startup when the database is empty
    daily_ai_limit: int = Field(default=0, ge=0)  # AI calls (chat, rule drafting, summary builds) per UTC day; 0 = no limit
    daily_mission_limit: int = Field(default=0, ge=0)  # new missions per UTC day; 0 = no limit

    @field_validator("database_url")
    @classmethod
    def _sqlalchemy_url(cls, v: str) -> str:
        # Hosted Postgres (e.g. Neon) hands out postgres:// or postgresql:// URLs; SQLAlchemy needs the driver name.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
