from sqlalchemy import create_engine, inspect, text
from app.db.privacy_migration import backfill_analysis_privacy


def test_legacy_analysis_migration_is_idempotent_and_preserves_history():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE analyses (id INTEGER PRIMARY KEY, result_json TEXT)"))
        conn.execute(text("CREATE TABLE evaluation_cache (key TEXT PRIMARY KEY)"))
        conn.execute(text("INSERT INTO analyses VALUES (1, 'old-result')"))
        conn.execute(text("INSERT INTO evaluation_cache VALUES ('old')"))
    backfill_analysis_privacy(engine)
    assert {"cache_key", "consent_version", "title", "favorite"} <= {
        col["name"] for col in inspect(engine).get_columns("analyses")
    }
    with engine.begin() as conn:
        assert conn.execute(text("SELECT result_json FROM analyses")).scalar() == "old-result"
        assert conn.execute(text("SELECT title, favorite FROM analyses")).one() == (None, None)
        assert conn.execute(text("SELECT count(*) FROM evaluation_cache")).scalar() == 0
        conn.execute(text("INSERT INTO evaluation_cache VALUES ('new')"))
    backfill_analysis_privacy(engine)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT key FROM evaluation_cache")).scalar() == "new"
        assert conn.execute(text("SELECT result_json FROM analyses")).scalar() == "old-result"
