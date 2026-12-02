"""Application configuration, loaded from environment variables (12-factor)."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- general ---
    app_name: str = "DocIntel"
    environment: str = "development"  # development | test | production
    log_level: str = "INFO"
    log_json: bool = False

    # --- infrastructure ---
    database_url: str = "sqlite:///./docintel.db"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    redis_url: str = "redis://localhost:6379/0"
    # celery: real background workers (production); thread: in-process pool (dev
    # without Redis); eager: synchronous (tests / evaluation)
    queue_mode: str = "celery"
    auto_create_tables: bool = False  # dev/test convenience; production uses Alembic
    storage_dir: str = "./storage"

    # --- security ---
    api_keys: str = "dev-key-change-me"  # comma separated list of accepted keys
    cors_origins: str = "http://localhost:3000"
    rate_limit_per_minute: int = 300
    max_upload_mb: int = 200
    max_files_per_request: int = 50
    max_pdf_pages: int = 3000
    max_image_pixels: int = 180_000_000  # decompression-bomb guard
    max_spreadsheet_uncompressed_mb: int = 500  # zip-bomb guard for xlsx

    # --- OCR ---
    ocr_lang: str = "eng"
    ocr_dpi: int = 300
    ocr_workers: int = 2
    ocr_min_text_chars: int = 40  # below this a PDF page is treated as scanned
    ocr_page_timeout_s: int = 90

    # --- extraction ---
    extractor: str = "hybrid"  # rules | llm | hybrid
    llm_provider: str = "anthropic"  # anthropic | openai (any OpenAI-compatible API)
    llm_model: str = "claude-haiku-5-5"
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    llm_max_chars: int = 24_000
    llm_max_concurrency: int = 4
    llm_timeout_s: int = 60
    llm_max_retries: int = 3
    date_day_first: bool = True  # how to read ambiguous 03/04/2025

    # --- validation ---
    amount_abs_tolerance: float = 0.02
    review_confidence_threshold: float = 0.6
    max_reasonable_tax_rate: float = 0.5

    # --- search / embeddings ---
    embedding_provider: str = "hashing"  # fastembed | hashing
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    chunk_chars: int = 900
    chunk_overlap: int = 120

    # --- jobs ---
    job_max_attempts: int = 3
    stale_job_minutes: int = 30

    @property
    def api_key_list(self) -> list[str]:
        return [k.strip() for k in self.api_keys.split(",") if k.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def llm_configured(self) -> bool:
        if self.llm_provider == "anthropic":
            return bool(self.anthropic_api_key)
        return bool(self.openai_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings_field = Field  # re-export for convenience in tests
