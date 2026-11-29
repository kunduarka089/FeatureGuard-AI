import json, os, sqlite3
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = Path(os.getenv("SQLITE_PATH", Path(__file__).resolve().parent.parent / "featureguard.db"))

def connect():
    if DATABASE_URL:
        import psycopg2
        from psycopg2.extras import RealDictCursor
        url = DATABASE_URL
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return psycopg2.connect(url, cursor_factory=RealDictCursor)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with connect() as db:
        if DATABASE_URL:
            db.cursor().execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id BIGSERIAL PRIMARY KEY,
                    event_name TEXT NOT NULL,
                    feature_name TEXT NOT NULL,
                    success BOOLEAN NOT NULL,
                    value DOUBLE PRECISION NOT NULL,
                    metadata TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        else:
            db.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_name TEXT NOT NULL,
                    feature_name TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    value REAL NOT NULL,
                    metadata TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        if DATABASE_URL:
            db.cursor().execute("""
                CREATE TABLE IF NOT EXISTS demo_seed_keys (
                    seed_key TEXT PRIMARY KEY,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        else:
            db.execute("""
                CREATE TABLE IF NOT EXISTS demo_seed_keys (
                    seed_key TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        db.commit()

def database_backend():
    return "postgresql" if DATABASE_URL else "sqlite"

def seed_events_once(seed_key, events):
    """Insert a demo dataset exactly once, atomically and persistently."""
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute(
                "INSERT INTO demo_seed_keys(seed_key) VALUES(%s) ON CONFLICT(seed_key) DO NOTHING RETURNING seed_key",
                (seed_key,)
            )
            claimed = cur.fetchone()
            if not claimed:
                db.commit()
                return False
            cur.executemany(
                "INSERT INTO events(event_name,feature_name,success,value,metadata) VALUES(%s,%s,%s,%s,%s)",
                [
                    (e["event_name"], e["feature_name"], bool(e["success"]), e["value"], json.dumps(e["metadata"]))
                    for e in events
                ]
            )
        else:
            cur = db.execute(
                "INSERT OR IGNORE INTO demo_seed_keys(seed_key) VALUES(?)",
                (seed_key,)
            )
            if cur.rowcount == 0:
                db.commit()
                return False
            db.executemany(
                "INSERT INTO events(event_name,feature_name,success,value,metadata) VALUES(?,?,?,?,?)",
                [
                    (e["event_name"], e["feature_name"], int(e["success"]), e["value"], json.dumps(e["metadata"]))
                    for e in events
                ]
            )
        db.commit()
        return True

def cleanup_legacy_demo_events_once():
    """Remove only obsolete synthetic demo batches from the previous dashboard."""
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute(
                "INSERT INTO demo_seed_keys(seed_key) VALUES(%s) ON CONFLICT(seed_key) DO NOTHING RETURNING seed_key",
                ("cleanup_legacy_demo_events_v1",)
            )
            if not cur.fetchone():
                db.commit()
                return 0
            cur.execute("""
                DELETE FROM events
                WHERE (
                    feature_name = 'checkout'
                    AND metadata::jsonb ->> 'source' = 'featureguard_demo_traffic'
                ) OR (
                    feature_name = 'ai_recommendations'
                    AND metadata::jsonb ->> 'sample' = 'intentionally_poor_demo_data'
                )
            """)
            removed = cur.rowcount
        else:
            cur = db.execute(
                "INSERT OR IGNORE INTO demo_seed_keys(seed_key) VALUES(?)",
                ("cleanup_legacy_demo_events_v1",)
            )
            if cur.rowcount == 0:
                db.commit()
                return 0
            cur = db.execute("""
                DELETE FROM events
                WHERE (
                    feature_name = 'checkout'
                    AND json_extract(metadata, '$.source') = 'featureguard_demo_traffic'
                ) OR (
                    feature_name = 'ai_recommendations'
                    AND json_extract(metadata, '$.sample') = 'intentionally_poor_demo_data'
                )
            """)
            removed = cur.rowcount
        db.commit()
        return removed


def save_event(event_name, feature_name, success, value, metadata):
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute(
                "INSERT INTO events(event_name, feature_name, success, value, metadata) VALUES(%s,%s,%s,%s,%s) RETURNING id",
                (event_name, feature_name, bool(success), value, json.dumps(metadata))
            )
            event_id = cur.fetchone()["id"]
        else:
            cur = db.execute(
                "INSERT INTO events(event_name, feature_name, success, value, metadata) VALUES(?,?,?,?,?)",
                (event_name, feature_name, int(success), value, json.dumps(metadata))
            )
            event_id = cur.lastrowid
        db.commit()
        return event_id

def recent_events(limit=100):
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute("SELECT id,event_name,feature_name,success,value,metadata,created_at FROM events ORDER BY id DESC LIMIT %s", (limit,))
            rows = cur.fetchall()
        else:
            rows = db.execute(
                "SELECT id,event_name,feature_name,success,value,metadata,created_at FROM events ORDER BY id DESC LIMIT ?",
                (limit,)
            ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item["metadata"]) if isinstance(item["metadata"], str) else item["metadata"]
        item["success"] = bool(item["success"])
        result.append(item)
    return result

def event_summary():
    with connect() as db:
        sql = """
            SELECT feature_name, COUNT(*) AS events,
                   SUM(CASE WHEN success THEN 1 ELSE 0 END) AS successes,
                   SUM(CASE WHEN NOT success THEN 1 ELSE 0 END) AS failures,
                   ROUND(AVG(value)::numeric, 3) AS average_value,
                   ROUND((SUM(CASE WHEN NOT success THEN 1 ELSE 0 END)::numeric / COUNT(*)), 3) AS failure_rate
            FROM events GROUP BY feature_name ORDER BY events DESC
        """ if DATABASE_URL else """
            SELECT feature_name, COUNT(*) AS events,
                   SUM(success) AS successes,
                   COUNT(*) - SUM(success) AS failures,
                   ROUND(AVG(value), 3) AS average_value,
                   ROUND(1.0 * (COUNT(*) - SUM(success)) / COUNT(*), 3) AS failure_rate
            FROM events GROUP BY feature_name ORDER BY events DESC
        """
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute(sql)
            rows = cur.fetchall()
        else:
            rows = db.execute(sql).fetchall()
    return [dict(row) for row in rows]

def cleanup_previous_featureguard_demo_once():
    """Replace the oversized demo telemetry while leaving unrelated events intact."""
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute("INSERT INTO demo_seed_keys(seed_key) VALUES(%s) ON CONFLICT(seed_key) DO NOTHING RETURNING seed_key",
                        ("cleanup_previous_featureguard_demo_v2",))
            if not cur.fetchone():
                db.commit()
                return 0
            cur.execute("""
                DELETE FROM events
                WHERE (feature_name = 'checkout'
                       AND metadata::jsonb ->> 'source' IN ('featureguard_demo_seed', 'real_storefront_interaction')
                       AND metadata::jsonb ->> 'feature_version' IN ('v1.0', 'v2.0'))
                   OR (feature_name = 'ai_recommendations'
                       AND metadata::jsonb ->> 'source' = 'featureguard_demo_seed')
            """)
            removed = cur.rowcount
        else:
            cur = db.execute("INSERT OR IGNORE INTO demo_seed_keys(seed_key) VALUES(?)",
                             ("cleanup_previous_featureguard_demo_v2",))
            if cur.rowcount == 0:
                db.commit()
                return 0
            cur = db.execute("""
                DELETE FROM events
                WHERE (feature_name = 'checkout'
                       AND json_extract(metadata, '$.source') IN ('featureguard_demo_seed', 'real_storefront_interaction')
                       AND json_extract(metadata, '$.feature_version') IN ('v1.0', 'v2.0'))
                   OR (feature_name = 'ai_recommendations'
                       AND json_extract(metadata, '$.source') = 'featureguard_demo_seed')
            """)
            removed = cur.rowcount
        db.commit()
        return removed

def cleanup_legacy_recommendation_demo_once():
    """Remove the single old storefront recommendation sample from the compact totals."""
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute("INSERT INTO demo_seed_keys(seed_key) VALUES(%s) ON CONFLICT(seed_key) DO NOTHING RETURNING seed_key",
                        ("cleanup_legacy_recommendation_demo_v3",))
            if not cur.fetchone():
                db.commit()
                return 0
            cur.execute("""
                DELETE FROM events
                WHERE feature_name = 'ai_recommendations'
                  AND metadata::jsonb ->> 'source' = 'demo_store'
            """)
            removed = cur.rowcount
        else:
            cur = db.execute("INSERT OR IGNORE INTO demo_seed_keys(seed_key) VALUES(?)",
                             ("cleanup_legacy_recommendation_demo_v3",))
            if cur.rowcount == 0:
                db.commit()
                return 0
            cur = db.execute("""
                DELETE FROM events
                WHERE feature_name = 'ai_recommendations'
                  AND json_extract(metadata, '$.source') = 'demo_store'
            """)
            removed = cur.rowcount
        db.commit()
        return removed


def reset_compact_demo_history_once():
    """Clear prior compact demo samples once so the v4 baseline starts clean."""
    with connect() as db:
        if DATABASE_URL:
            cur = db.cursor()
            cur.execute(
                "INSERT INTO demo_seed_keys(seed_key) VALUES(%s) ON CONFLICT(seed_key) DO NOTHING RETURNING seed_key",
                ("reset_compact_demo_history_v4",)
            )
            if not cur.fetchone():
                db.commit()
                return 0
            cur.execute("""
                DELETE FROM events
                WHERE (
                    feature_name = 'checkout'
                    AND metadata::jsonb ->> 'source' IN ('featureguard_demo_seed', 'real_storefront_interaction')
                    AND metadata::jsonb ->> 'feature_version' IN ('v1.0', 'v2.0')
                ) OR (
                    feature_name = 'ai_recommendations'
                    AND metadata::jsonb ->> 'source' = 'featureguard_demo_seed'
                )
            """)
            removed = cur.rowcount
        else:
            cur = db.execute(
                "INSERT OR IGNORE INTO demo_seed_keys(seed_key) VALUES(?)",
                ("reset_compact_demo_history_v4",)
            )
            if cur.rowcount == 0:
                db.commit()
                return 0
            cur = db.execute("""
                DELETE FROM events
                WHERE (
                    feature_name = 'checkout'
                    AND json_extract(metadata, '$.source') IN ('featureguard_demo_seed', 'real_storefront_interaction')
                    AND json_extract(metadata, '$.feature_version') IN ('v1.0', 'v2.0')
                ) OR (
                    feature_name = 'ai_recommendations'
                    AND json_extract(metadata, '$.source') = 'featureguard_demo_seed'
                )
            """)
            removed = cur.rowcount
        db.commit()
        return removed
