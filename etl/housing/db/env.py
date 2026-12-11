"""Alembic migration environment.

Supplies ``sqlalchemy.url`` from :class:`common.settings.Settings`
(env ``DATABASE_URL``) so that alembic.ini never contains credentials and
every component reads configuration from the single frozen surface.
"""

import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine

# Make `common` importable regardless of where alembic is invoked from.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from common.settings import Settings  # noqa: E402


def _sqlalchemy_url() -> str:
    """DATABASE_URL, normalized to the psycopg (v3) SQLAlchemy driver."""
    url = Settings().database_url
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def run_migrations_online() -> None:
    engine = create_engine(_sqlalchemy_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise RuntimeError(
        "Offline (--sql) mode is not supported; migrations require a live "
        "database connection (raw-table guards inspect the catalog)."
    )

run_migrations_online()
