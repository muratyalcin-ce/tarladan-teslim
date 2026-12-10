import asyncio
import os
import sys

# psycopg async modu Windows'un varsayılan ProactorEventLoop'uyla çalışmaz.
# Policy'yi değiştirmek pytest-asyncio'nun döngülerini ve TestClient'ın (anyio)
# döngüsünü birlikte SelectorEventLoop yapar. Linux/CI'da hiçbir şey değişmez.
# Not: set_event_loop_policy Python 3.14'te kullanımdan kalkıyor; proje 3.13'e sabit.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://tarladan:devpassword@127.0.0.1:5433/tarladan_test",
    ),
)
os.environ.setdefault("SESSION_SECRET", "test-session-secret-" + "x" * 32)

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db import engine
from app.main import app


@pytest.fixture(autouse=True)
async def clean_database():
    test_engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        async with test_engine.begin() as connection:
            await connection.execute(
                text(
                    "TRUNCATE TABLE users, groups, group_pickup_days, memberships, "
                    "catalog_products, harvest_lists, harvest_list_items, orders, order_items, "
                    "delivery_codes, notifications "
                    "RESTART IDENTITY CASCADE"
                )
            )
        yield
    finally:
        await test_engine.dispose()
        await engine.dispose()


@pytest.fixture
async def db_session() -> AsyncSession:
    test_engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            yield session
    finally:
        await test_engine.dispose()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
async def async_client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as test_client:
        yield test_client
