"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings shared by the agent application."""

    data_mode: Literal["mock", "real"]
    database_url: str
    backend_base_url: AnyHttpUrl
    dashboard_origin: AnyHttpUrl
    policy_max_file_bytes: int = Field(default=10_000_000, gt=0)
    policy_similarity_cutoff: float = Field(default=0.66, ge=-1.0, le=1.0)
    policy_keyword_overlap_cutoff: float = Field(default=0.5, ge=0.0, le=1.0)
    rag_debug: bool = False
    rag_llm_rerank: bool = True
    rag_rerank_timeout_seconds: float = Field(default=10.0, gt=0)
    rag_rerank_reserve_seconds: float = Field(default=5.0, ge=0)
    rag_rrf_k: int = Field(default=60, gt=0)
    rag_bm25_k1: float = Field(default=1.2, gt=0)
    rag_bm25_b: float = Field(default=0.75, ge=0, le=1)
    rag_topic_boost: float = Field(default=0.005, ge=0)
    gemini_api_key: SecretStr | None = None
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dimensions: int = Field(default=768, gt=0)
    gemini_embedding_timeout_seconds: float = Field(default=10.0, gt=0)
    gemini_generation_model: str = "gemini-3.5-flash-lite"
    gemini_generation_timeout_seconds: float = Field(default=20.0, gt=0)
    qwen3_base_url: str = ""
    qwen3_generation_timeout_seconds: float = Field(default=20.0, gt=0)
    llm_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    provider_credentials_key: SecretStr | None = None
    groq_generation_timeout_seconds: float = Field(default=20.0, gt=0)
    embedding_cache_ttl_seconds: int = Field(default=604800, ge=0)
    embedding_cache_max_entries: int = Field(default=512, ge=0)
    embedding_cache_max_bytes: int = Field(default=32_000_000, ge=0)
    rerank_cache_ttl_seconds: int = Field(default=86400, ge=0)
    rerank_cache_max_entries: int = Field(default=512, ge=0)
    rerank_cache_max_bytes: int = Field(default=4_000_000, ge=0)
    answer_cache_ttl_seconds: int = Field(default=86400, ge=0)
    answer_cache_max_entries: int = Field(default=256, ge=0)
    answer_cache_max_bytes: int = Field(default=4_000_000, ge=0)
    tool_call_limit_per_request: int = Field(default=5, gt=0)
    tool_timeout_seconds: float = Field(default=35.0, gt=0)
    export_backend_timeout_seconds: float = Field(default=1.5, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return one settings instance for the process."""

    return Settings()
