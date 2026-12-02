"""Test configuration.

By default tests run on a throw-away SQLite database with synchronous ("eager")
job execution, the rule-based extractor and the offline hashing embedder, so
`pytest` needs nothing but Python + Tesseract. Set TEST_DATABASE_URL to run the
same suite against PostgreSQL + pgvector (`make test-pg`).
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="docintel-test-")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_TMP}/test.db")
os.environ.update({
    "QUEUE_MODE": "eager", "AUTO_CREATE_TABLES": "false", "STORAGE_DIR": f"{_TMP}/storage",
    "API_KEYS": "test-key,second-key", "ENVIRONMENT": "test", "EXTRACTOR": "rules",
    "EMBEDDING_PROVIDER": "hashing", "LOG_LEVEL": "WARNING", "RATE_LIMIT_PER_MINUTE": "100000",
    "OCR_WORKERS": "2", "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "",
})

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import Base, create_all, get_engine  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database():
    engine = get_engine()
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.drop_all(engine)
    create_all()
    yield
    if engine.dialect.name == "postgresql":
        Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def _clean_tables():
    yield
    with get_engine().begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as c:
        c.headers["X-API-Key"] = "test-key"
        yield c


@pytest.fixture(scope="session")
def files(tmp_path_factory):
    """Session-cached sample documents (generation + rasterisation is the slow part)."""
    from tests.factories import SampleFiles

    return SampleFiles(tmp_path_factory.mktemp("samples"))
