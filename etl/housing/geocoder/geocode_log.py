"""Request-outcome logging to ``app.geocode_log``.

Every /geocode request outcome is recorded (task 8.c computes a 7-day
failure rate from this table). Writes go through
``common.settings.Settings().database_url``; if the database is
unreachable the service degrades to Python-logging only — geocoding
itself is never blocked by the log.

Alembic revision ``2c01`` (db/migrations/2c01_geocode_log.py) owns the
table in the migration chain; :meth:`GeocodeLog.bootstrap` additionally
issues ``CREATE TABLE IF NOT EXISTS`` so the service works before the
migration lands.
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger("geocoder.geocode_log")

BOOTSTRAP_SQL = """
CREATE SCHEMA IF NOT EXISTS app;
CREATE TABLE IF NOT EXISTS app.geocode_log (
  id bigserial PRIMARY KEY,
  requested_at timestamptz NOT NULL DEFAULT now(),
  input_address text NOT NULL,
  success boolean NOT NULL,
  bbl char(10),
  error text
);
"""

INSERT_SQL = """
INSERT INTO app.geocode_log (input_address, success, bbl, error)
VALUES (%s, %s, %s, %s)
"""

# After a connection failure, don't retry for this many seconds so a
# down database can't add per-request latency.
RETRY_INTERVAL = 30.0


class GeocodeLog:
    """Best-effort writer for ``app.geocode_log``."""

    def __init__(self, dsn: str | None) -> None:
        self._dsn = dsn
        self._conn = None
        self._next_retry = 0.0
        if dsn is None:
            logger.warning(
                "no database_url configured; geocode_log degrades to log-only"
            )

    # -- connection management -----------------------------------------

    def _connect(self):
        if self._dsn is None:
            return None
        if self._conn is not None and not self._conn.closed:
            return self._conn
        now = time.monotonic()
        if now < self._next_retry:
            return None
        try:
            import psycopg

            self._conn = psycopg.connect(self._dsn, autocommit=True)
            return self._conn
        except Exception as exc:
            self._conn = None
            self._next_retry = now + RETRY_INTERVAL
            logger.warning("geocode_log: database unreachable (%s); log-only", exc)
            return None

    def bootstrap(self) -> bool:
        """Create ``app.geocode_log`` if missing. Best-effort."""
        conn = self._connect()
        if conn is None:
            return False
        try:
            conn.execute(BOOTSTRAP_SQL)
            return True
        except Exception as exc:
            logger.warning("geocode_log: bootstrap failed (%s)", exc)
            self._drop_connection()
            return False

    def record(
        self,
        input_address: str,
        success: bool,
        bbl: str | None = None,
        error: str | None = None,
    ) -> bool:
        """Record one request outcome. Never raises."""
        conn = self._connect()
        if conn is None:
            logger.info(
                "geocode_log (db-less): input=%r success=%s bbl=%s error=%s",
                input_address, success, bbl, error,
            )
            return False
        try:
            conn.execute(INSERT_SQL, (input_address, success, bbl, error))
            return True
        except Exception as exc:
            logger.warning("geocode_log: insert failed (%s); log-only", exc)
            self._drop_connection()
            self._next_retry = time.monotonic() + RETRY_INTERVAL
            return False

    def close(self) -> None:
        self._drop_connection()

    def _drop_connection(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
