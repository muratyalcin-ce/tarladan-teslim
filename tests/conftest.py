import os

os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://tarladan:devpassword@localhost:5433/tarladan_test",
    ),
)
os.environ.setdefault("SESSION_SECRET", "test-session-secret-" + "x" * 32)

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
