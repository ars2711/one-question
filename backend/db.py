"""DB helpers for One Honest Question.

Important: While we store raw response text in the database (so we can aggregate),
we never return raw responses in any API response.
"""

from __future__ import annotations

import os
import sqlite3
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

try:
    import psycopg2
    import psycopg2.extras
    from psycopg2.extensions import connection as PgConnection
    HAS_POSTGRES = True
except ImportError:
    HAS_POSTGRES = False


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class DbConfig:
    db_path: str | None = None
    db_url: str | None = None


def get_db_config() -> DbConfig:
    # If DATABASE_URL is set, use it (Postgres).
    # Otherwise fallback to SQLite file.
    db_url = os.environ.get("DATABASE_URL")
    if db_url:
        return DbConfig(db_url=db_url)
    
    default_path = os.path.join(os.path.dirname(__file__), "one_honest_question.sqlite")
    return DbConfig(db_path=os.environ.get("DB_PATH", default_path))


class DBAdapter:
    """Interface to unify SQLite and Postgres interactions."""
    def execute(self, sql: str, params: tuple = ()) -> Any: ...
    def executescript(self, sql: str) -> None: ...
    def fetchone(self) -> Any: ...
    def fetchall(self) -> list[Any]: ...
    def commit(self) -> None: ...
    def close(self) -> None: ...
    def __enter__(self) -> "DBAdapter": ...
    def __exit__(self, exc_type, exc_val, exc_tb) -> None: ...


class SQLiteAdapter(DBAdapter):
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._cursor = None

    def execute(self, sql: str, params: tuple = ()) -> Any:
        # SQLite uses ? placeholders.
        self._cursor = self._conn.execute(sql, params)
        return self._cursor

    def executescript(self, sql: str) -> None:
        self._conn.executescript(sql)

    def fetchone(self) -> Any:
        return self._cursor.fetchone() if self._cursor else None

    def fetchall(self) -> list[Any]:
        return self._cursor.fetchall() if self._cursor else []

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self._conn.rollback()
        else:
            self._conn.commit()
        self.close()

    def get_raw_conn(self):
        return self._conn


class PostgresAdapter(DBAdapter):
    def __init__(self, dsn: str):
        if not HAS_POSTGRES:
            raise RuntimeError("psycopg2 not installed. Cannot connect to Postgres.")
        self._conn = psycopg2.connect(dsn)
        self._cursor = self._conn.cursor(cursor_factory=psycopg2.extras.DictCursor)

    def execute(self, sql: str, params: tuple = ()) -> Any:
        # Transform ? -> %s for Postgres
        # Simple regex replacement (assumes ? not in strings, strict enough for this app)
        pg_sql = re.sub(r'\?', '%s', sql)
        
        # MVP compatibility fixes for SQLite -> Postgres syntax in migrate_db calls
        if "CREATE TABLE" in pg_sql.upper():
            pg_sql = pg_sql.replace("AUTOINCREMENT", "")
            if "INTEGER PRIMARY KEY" in pg_sql:
                pg_sql = pg_sql.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY")

        self._cursor.execute(pg_sql, params)
        return self._cursor

    def executescript(self, sql: str) -> None:
        # Postgres driver lacks executescript, split simple statements
        # Note: This is brittle for complex logic but sufficient for simple schema.
        # Ideally, use proper migrations (alembic) for Postgres.

        # Remove SQLite specific PRAGMA lines
        pg_sql = re.sub(r'^\s*PRAGMA\s+.*$', '', sql, flags=re.MULTILINE | re.IGNORECASE)

        pg_sql = re.sub(r'\?', '%s', pg_sql)
        # Handle SQLite-specific syntax removals
        pg_sql = pg_sql.replace("AUTOINCREMENT", "") # SERIAL handles auto inc
        
        # Split by semicolon but ignore inside trigger/functions (basic split)
        statements = [s.strip() for s in pg_sql.split(';') if s.strip()]
        for stmt in statements:
             # Fix SQLite primary key syntax to Postgres SERIAL if needed
            if "INTEGER PRIMARY KEY" in stmt and "CREATE TABLE" in stmt:
                stmt = stmt.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY")
            
            try:
                self._cursor.execute(stmt)
            except Exception as e:
                # Ignore "already exists" errors for MVP "idempotency"
                self._conn.rollback() 
                # Re-raise unless it's innocent
                if "already exists" not in str(e):
                    raise e

    def fetchone(self) -> Any:
        return self._cursor.fetchone()

    def fetchall(self) -> list[Any]:
        return self._cursor.fetchall()

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self._conn.rollback()
        else:
            self._conn.commit()
        self.close()


def connect() -> DBAdapter:
    cfg = get_db_config()
    if cfg.db_url:
        return PostgresAdapter(cfg.db_url)
    return SQLiteAdapter(cfg.db_path)


def init_db() -> None:
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r", encoding="utf-8") as f:
        schema_sql = f.read()

    with connect() as conn:
        conn.executescript(schema_sql)
        migrate_db(conn)
        ensure_question_pool_seed(conn)


def _table_columns(conn: DBAdapter, table: str) -> set[str]:
    cfg = get_db_config()
    if cfg.db_url:
        # Postgres introspection
        conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            (table,)
        )
        return {r["column_name"] for r in conn.fetchall()}
    
    # SQLite introspection
    # Using private access to raw conn if needed, but better to execute PRAGMA via adapter
    # The adapter.execute returns cursor/iterator
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


def _index_exists(conn: DBAdapter, index_name: str) -> bool:
    cfg = get_db_config()
    if cfg.db_url:
        conn.execute(
            "SELECT 1 FROM pg_indexes WHERE indexname = ?", (index_name,)
        )
        return bool(conn.fetchone())

    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ? LIMIT 1",
        (index_name,),
    ).fetchone()
    return bool(row)


def migrate_db(conn: DBAdapter) -> None:
    """Best-effort migrations for evolving the MVP schema.

    SQLite does not apply new columns when using CREATE TABLE IF NOT EXISTS.
    This function adds missing columns/tables/indexes in-place.
    """
    cfg = get_db_config()
    existing_tables = set()
    
    if cfg.db_url:
        conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        existing_tables = {r["table_name"] for r in conn.fetchall()}
    else:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        existing_tables = {r["name"] for r in rows}

    # weeks: question type + locking
    if "weeks" in existing_tables:
        cols = _table_columns(conn, "weeks")
        if "question_type" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN question_type TEXT NOT NULL DEFAULT 'free_text'")
        if "expires_at" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN expires_at TEXT")
        if "is_locked" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN is_locked INTEGER NOT NULL DEFAULT 0")
        if "locked_at" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN locked_at TEXT")
        if "archived_response_count" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN archived_response_count INTEGER DEFAULT NULL")

    # responses: structured fields + anonymous safety fields
    if "responses" in existing_tables:
        cols = _table_columns(conn, "responses")
        if "choice_option_id" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN choice_option_id INTEGER")
        if "scale_value" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN scale_value INTEGER")
        if "city" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN city TEXT")
        if "age" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN age INTEGER")
        if "gender" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN gender TEXT")
        if "sid" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN sid TEXT")
            # Populate legacy rows with a placeholder so uniqueness/indexing can work going forward.
            conn.execute("UPDATE responses SET sid = COALESCE(sid, 'legacy')")
        if "ip_hash" not in cols:
            conn.execute("ALTER TABLE responses ADD COLUMN ip_hash TEXT")
            conn.execute("UPDATE responses SET ip_hash = COALESCE(ip_hash, 'legacy')")

    # New tables
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS question_options (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          week_id INTEGER NOT NULL,
          option_text TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE CASCADE
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS insights (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          week_id INTEGER NOT NULL,
          rank INTEGER NOT NULL,
          text TEXT NOT NULL,
          approved INTEGER NOT NULL DEFAULT 1,
          updated_at TEXT NOT NULL,
          created_at TEXT NOT NULL,
          FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE CASCADE
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS question_suggestions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          suggestion_text TEXT NOT NULL,
          suggested_type TEXT,
          suggested_options_text TEXT,
          sid TEXT NOT NULL,
          ip_hash TEXT NOT NULL,
          created_at TEXT NOT NULL,
          is_reviewed INTEGER NOT NULL DEFAULT 0,
          is_used INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    # Question pool + used archive + user ideas
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS question_pool (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          question_text TEXT NOT NULL,
          question_type TEXT NOT NULL DEFAULT 'free_text',
          options_text TEXT,
          is_active INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS used_questions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          question_text TEXT NOT NULL,
          question_type TEXT NOT NULL,
          options_text TEXT,
          used_week_start_date TEXT NOT NULL,
          week_id INTEGER,
          source_pool_id INTEGER,
          source_suggestion_id INTEGER,
          created_at TEXT NOT NULL,
          FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE SET NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_ideas (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          idea_text TEXT NOT NULL,
          kind TEXT,
          sid TEXT NOT NULL,
          ip_hash TEXT NOT NULL,
          created_at TEXT NOT NULL,
          is_reviewed INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    # Indexes
    if not _index_exists(conn, "idx_question_options_week_id"):
        conn.execute("CREATE INDEX IF NOT EXISTS idx_question_options_week_id ON question_options(week_id)")

    if not _index_exists(conn, "idx_insights_week_rank_unique"):
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_insights_week_rank_unique ON insights(week_id, rank)")

    if not _index_exists(conn, "idx_responses_ip_hash_created"):
        conn.execute("CREATE INDEX IF NOT EXISTS idx_responses_ip_hash_created ON responses(ip_hash, created_at)")
    if not _index_exists(conn, "idx_responses_sid_created"):
        conn.execute("CREATE INDEX IF NOT EXISTS idx_responses_sid_created ON responses(sid, created_at)")

    if not _index_exists(conn, "idx_question_suggestions_created_at"):
        conn.execute("CREATE INDEX IF NOT EXISTS idx_question_suggestions_created_at ON question_suggestions(created_at)")

    if not _index_exists(conn, "idx_question_pool_active_created"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_question_pool_active_created ON question_pool(is_active, created_at)"
        )

    if not _index_exists(conn, "idx_used_questions_used_week_start"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_used_questions_used_week_start ON used_questions(used_week_start_date)"
        )
    if not _index_exists(conn, "idx_used_questions_week_id"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_used_questions_week_id ON used_questions(week_id)"
        )

    if not _index_exists(conn, "idx_used_questions_week_id_unique"):
        # Enforce one used_questions row per week.
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_used_questions_week_id_unique ON used_questions(week_id) WHERE week_id IS NOT NULL"
        )

    if not _index_exists(conn, "idx_user_ideas_created_at"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_ideas_created_at ON user_ideas(created_at)"
        )

    # Make duplicate submissions hard: one response per sid per week.
    # If legacy DB has duplicates with sid='legacy', this can fail; only create if safe.
    if not _index_exists(conn, "idx_responses_week_sid_unique"):
        try:
            conn.execute("CREATE UNIQUE INDEX idx_responses_week_sid_unique ON responses(week_id, sid)")
        except Exception:
            # Fall back to non-unique index if existing data violates uniqueness (e.g. Postgres UniqueViolation or SQLite IntegrityError)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_responses_week_sid ON responses(week_id, sid)")

    # Subscriptions: check/add phone and index
    if "subscriptions" in existing_tables:
        cols = _table_columns(conn, "subscriptions")
        if "phone" not in cols:
            conn.execute("ALTER TABLE subscriptions ADD COLUMN phone TEXT")
        
        # Ensure index exists regardless of whether we just added the column or it existed
        if not _index_exists(conn, "idx_subscriptions_phone"):
            try:
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_subscriptions_phone ON subscriptions(phone) WHERE phone IS NOT NULL")
            except Exception:
                # Fallback
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_subscriptions_phone ON subscriptions(phone)")

    # Push subscriptions
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS push_subscriptions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          endpoint TEXT NOT NULL,
          p256dh TEXT NOT NULL,
          auth TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    if not _index_exists(conn, "idx_push_endpoint"):
         conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_push_endpoint ON push_subscriptions(endpoint)")

    conn.commit()


def ensure_question_pool_seed(conn: DBAdapter) -> None:
    """Seed a starter question pool if it's empty.

    This keeps the app usable out-of-the-box and enables automatic weekly rollover.
    """
    try:
        row = conn.execute("SELECT COUNT(*) AS c FROM question_pool").fetchone()
        if row and int(row["c"]) > 0:
            return
    except Exception:
        return

    now = utc_now_iso()
    starter = [
        ("What’s one small change that would improve your life right now?", "free_text", None),
        ("What’s something you’re avoiding—and why?", "free_text", None),
        ("What’s one thing you wish more people understood about you?", "free_text", None),
        ("How would you rate your stress this week?", "scale_1_5", None),
        (
            "Which one would help you most this week?",
            "multiple_choice",
            "More rest\nMore focus\nMore connection\nMore confidence",
        ),
    ]
    for text, qtype, opts in starter:
        conn.execute(
            """
            INSERT INTO question_pool (question_text, question_type, options_text, is_active, created_at, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            """,
            (text, qtype, opts, now, now),
        )
    conn.commit()



def get_dashboard_stats() -> dict[str, int]:
    with connect() as conn:
        total_responses = conn.execute("SELECT COUNT(*) as c FROM responses").fetchone()["c"]
        
        # Count unique sids
        unique_visitors = conn.execute("SELECT COUNT(DISTINCT sid) as c FROM responses").fetchone()["c"]
        
        today_iso = utc_now_iso()[:10]  # YYYY-MM-DD
        responses_today = conn.execute(
            "SELECT COUNT(*) as c FROM responses WHERE created_at LIKE ?", 
            (today_iso + '%',)
        ).fetchone()["c"]
        
        return {
            "total_responses": total_responses,
            "unique_visitors": unique_visitors,
            "responses_today": responses_today
        }


def get_recent_responses(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT r.*, w.question_text
            FROM responses r
            LEFT JOIN weeks w ON r.week_id = w.id
            ORDER BY r.created_at DESC
            LIMIT ?
            """,
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def ensure_seed_week() -> None:
    """Create an initial current week with an example question if none exists."""
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM weeks WHERE is_current = 1 LIMIT 1"
        ).fetchone()
        if row:
            return

        # Default example weekly question
        from .week import current_week_start_date, week_expires_at_iso

        week_start = current_week_start_date()
        now = utc_now_iso()

        # Prefer pulling from the admin-managed pool.
        pool_row = conn.execute(
            """
            SELECT id, question_text, question_type, options_text
            FROM question_pool
            WHERE is_active = 1
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        ).fetchone()

        question_text = "What’s one small change that would improve your life right now?"
        question_type = "free_text"
        options_text = None
        source_pool_id = None

        if pool_row:
            question_text = pool_row["question_text"]
            question_type = (pool_row["question_type"] or "free_text").strip() or "free_text"
            options_text = pool_row["options_text"]
            source_pool_id = int(pool_row["id"])

        conn.execute(
            """
            INSERT INTO weeks (week_start_date, question_text, question_type, expires_at, created_at, is_current)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (week_start, question_text, question_type, week_expires_at_iso(week_start), now),
        )
        
        # Portable ID retrieval (avoids last_insert_rowid vs RETURNING differences)
        week_row = conn.execute("SELECT id FROM weeks WHERE week_start_date = ?", (week_start,)).fetchone()
        week_id = week_row["id"]

        if question_type == "multiple_choice" and options_text:
            lines = [ln.strip() for ln in str(options_text).splitlines() if ln.strip()]
            for idx, opt in enumerate(lines):
                conn.execute(
                    "INSERT INTO question_options (week_id, option_text, sort_order, created_at) VALUES (?, ?, ?, ?)",
                    (week_id, opt, idx, now),
                )

        # Archive the selected question as used and remove from pool.
        conn.execute(
            """
            INSERT INTO used_questions (question_text, question_type, options_text, used_week_start_date, week_id, source_pool_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (question_text, question_type, options_text, week_start, week_id, source_pool_id, now),
        )
        if source_pool_id is not None:
            conn.execute("DELETE FROM question_pool WHERE id = ?", (source_pool_id,))

        conn.commit()
