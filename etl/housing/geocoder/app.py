"""Local geocoder HTTP service.

FROZEN HTTP CONTRACT (consumed by task 3.e; do not change):

- ``GET /geocode?address=...`` ->
  ``200 {bbl, bin, normalized_address, borough, confidence}`` or
  ``404 {error, input}``
- ``GET /health`` -> ``{status, geosupport_loaded}``

Run via ``just geocoder`` (uvicorn on 127.0.0.1:8081; requires the
operator-provided GEOFILES / LD_LIBRARY_PATH for DCP Geosupport).
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from geocoder.core import GeocodeError, Geocoder
from geocoder.geocode_log import GeocodeLog

logger = logging.getLogger("geocoder.app")


def _database_url() -> str | None:
    """Settings().database_url, or None (degrade to log-only)."""
    try:
        from common.settings import Settings

        return Settings().database_url
    except Exception as exc:
        logger.warning("settings unavailable (%s); geocode_log is log-only", exc)
        return None


def create_app(geocoder: Geocoder | None = None, log: GeocodeLog | None = None) -> FastAPI:
    """App factory; ``geocoder``/``log`` are injectable for tests."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.geocoder = geocoder if geocoder is not None else Geocoder()
        app.state.log = log if log is not None else GeocodeLog(_database_url())
        app.state.log.bootstrap()
        yield
        app.state.log.close()

    app = FastAPI(title="ratemylandlord geocoder", lifespan=lifespan)

    @app.get("/geocode")
    def geocode(address: str = Query(..., min_length=1)):
        try:
            result = app.state.geocoder.geocode(address)
        except GeocodeError as exc:
            detail = exc.message
            if exc.return_code:
                detail += f" [GRC {exc.return_code}"
                detail += f"/{exc.reason_code}]" if exc.reason_code else "]"
            app.state.log.record(address, success=False, error=detail)
            return JSONResponse(
                status_code=404, content={"error": detail, "input": address}
            )
        except Exception as exc:  # geosupport not loaded, etc.
            logger.exception("geocode failed for %r", address)
            detail = f"internal geocoder error: {exc}"
            app.state.log.record(address, success=False, error=detail)
            return JSONResponse(
                status_code=404, content={"error": detail, "input": address}
            )
        app.state.log.record(address, success=True, bbl=result.bbl)
        return {
            "bbl": result.bbl,
            "bin": result.bin,
            "normalized_address": result.normalized_address,
            "borough": result.borough,
            "confidence": result.confidence,
        }

    @app.get("/health")
    def health():
        loaded = app.state.geocoder.loaded()
        return {"status": "ok" if loaded else "degraded", "geosupport_loaded": loaded}

    return app


app = create_app()
