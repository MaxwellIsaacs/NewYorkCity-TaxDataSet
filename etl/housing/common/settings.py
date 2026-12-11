"""Project-wide configuration.

This is the ONLY config surface for the whole project. Every component reads
its configuration from an instance of :class:`Settings`; nothing else reads
environment variables directly.

FROZEN: downstream tasks may not edit this file.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Env-driven settings (e.g. ``DATABASE_URL`` -> ``database_url``)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Postgres DSN for the application database (env: DATABASE_URL).
    database_url: str

    # Base URL of the local geocoder service (env: GEOCODER_URL).
    geocoder_url: str = "http://127.0.0.1:8081"

    # Portfolio graph edges weaker than this are pruned during rebuild
    # (env: PORTFOLIO_EDGE_PRUNE_THRESHOLD).
    portfolio_edge_prune_threshold: int = 50

    # Directory where database dumps are written (env: DUMP_DIR).
    dump_dir: str = "/var/lib/ratemylandlord/dumps"

    # Telegram notification credentials (env: TELEGRAM_BOT_TOKEN,
    # TELEGRAM_CHAT_ID). Optional; ops.notify no-ops without them.
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None

    # Socrata application token for higher API rate limits
    # (env: SOCRATA_APP_TOKEN). Optional.
    socrata_app_token: str | None = None
