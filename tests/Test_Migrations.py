
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

import backend.models  # noqa: F401  (registers the tables on Base.metadata)
from backend.database import Base


def _find_project_root() -> Path:
    """The folder that holds alembic.ini, found by walking up from this file."""
    here = Path(__file__).resolve().parent
    for folder in (here, *here.parents):
        if (folder / "alembic.ini").exists():
            return folder
    raise RuntimeError(f"Could not find alembic.ini in {here} or any folder above it")


PROJECT_ROOT = _find_project_root()


def _tail(text_: str, lines: int = 40) -> str:
    """The last lines of alembic's output (SQL logging makes the start very long)."""
    return "\n".join(text_.strip().splitlines()[-lines:])


def _run_alembic(database_url, *args):
    """Run "python -m alembic <args>" against the given database.

    A separate process is used so alembic reads its settings exactly as it does when
    you type the command yourself. DATABASE_URL is replaced for that process only,
    so alembic builds the throwaway database instead of the real one.
    """
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=PROJECT_ROOT,
        env={**os.environ, "DATABASE_URL": database_url.render_as_string(hide_password=False)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


@pytest.fixture
def empty_database_url():
    """A brand-new empty database, created for one test and dropped afterwards."""
    server_url = make_url(os.environ["TEST_DATABASE_URL"])
    name = f"{server_url.database}_migrations_{uuid.uuid4().hex[:8]}"
    # The name comes from the test database's own name, so it can never be the real one.
    assert "test" in name and re.fullmatch(r"[A-Za-z0-9_]+", name), name

    # CREATE DATABASE can't run inside a transaction, hence AUTOCOMMIT.
    # (The database user needs the CREATEDB permission. The default "postgres" user has it.)
    admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield server_url.set(database=name)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin.dispose()


def test_migrations_have_a_single_head(monkeypatch):
    monkeypatch.chdir(PROJECT_ROOT)  # alembic.ini may use a path relative to this folder
    script = ScriptDirectory.from_config(Config("alembic.ini"))

    heads = script.get_heads()

    assert len(heads) == 1, (
        f"The migration history has {len(heads)} heads: {heads}. "
        "Usually an old revision file is still in alembic/versions, or two revisions "
        "share the same parent. 'alembic upgrade head' will refuse to run."
    )


def test_fresh_database_builds_from_migrations_and_matches_models(empty_database_url, monkeypatch):
    monkeypatch.chdir(PROJECT_ROOT)

    upgrade = _run_alembic(empty_database_url, "upgrade", "head")
    assert upgrade.returncode == 0, (
        "'alembic upgrade head' failed on an empty database:\n"
        + _tail(upgrade.stdout + "\n" + upgrade.stderr)
    )

    # Prove alembic really built the throwaway database. If alembic/env.py ignored the
    # DATABASE_URL override, it would have run against some other database, and the
    # "alembic check" below would be checking the wrong thing.
    engine = create_engine(empty_database_url)
    try:
        tables = set(inspect(engine).get_table_names())
        versions = []
        if "alembic_version" in tables:
            with engine.connect() as conn:
                versions = conn.execute(
                    text("select version_num from alembic_version")).scalars().all()
    finally:
        engine.dispose()
    missing = set(Base.metadata.tables) - tables
    assert not missing and versions, (
        f"alembic did not build the throwaway database (missing tables: {sorted(missing)}). "
        "Check that alembic/env.py gets its database URL from backend.database "
        "(which reads DATABASE_URL) and does not hard-code or override it."
    )
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert versions == [script.get_current_head()]

    check = _run_alembic(empty_database_url, "check")
    assert check.returncode == 0, (
        "The migrations do not produce the schema that backend/models.py describes "
        "(did you change a model without writing a migration?):\n"
        + _tail(check.stdout + "\n" + check.stderr)
    )
