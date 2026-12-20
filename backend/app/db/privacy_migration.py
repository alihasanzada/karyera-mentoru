from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def backfill_analysis_privacy(engine: Engine) -> None:
    """Add nullable audit fields to existing databases; invalidate unlinked cache only."""
    with engine.begin() as connection:
        columns = {col["name"] for col in inspect(connection).get_columns("analyses")}
        if "cache_key" not in columns:
            connection.execute(text("ALTER TABLE analyses ADD COLUMN cache_key VARCHAR(64)"))
            # Legacy cache entries cannot be mapped reliably to individual history rows.
            connection.execute(text("DELETE FROM evaluation_cache"))
        if "consent_version" not in columns:
            connection.execute(text("ALTER TABLE analyses ADD COLUMN consent_version VARCHAR(32)"))
