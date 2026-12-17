"""Schema tests run against a real PostgreSQL given by TEST_DATABASE_URL.
They are skipped when it is not set. The database is wiped by every run."""

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parent.parent
URL = os.environ.get("TEST_DATABASE_URL")


def alembic_config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", URL)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def migrated():
    if not URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return cfg


@pytest.fixture
async def conn(migrated):
    engine = create_async_engine(URL)
    async with engine.connect() as connection:
        await connection.execute(
            text(
                "TRUNCATE reminders, bookings, blocks, day_off, working_hours, services, clients "
                "RESTART IDENTITY CASCADE"
            )
        )
        await connection.commit()
        yield connection
    await engine.dispose()
