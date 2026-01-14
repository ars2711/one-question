"""DB helpers for One Honest Question.

Important: While we store raw response text in the database (so we can aggregate),
we never return raw responses in any API response.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class DbConfig:
    db_path: str


def get_db_config() -> DbConfig:
    # Store DB beside backend for a simple MVP.
    default_path = os.path.join(os.path.dirname(__file__), "one_honest_question.sqlite")
    return DbConfig(db_path=os.environ.get("DB_PATH", default_path))


def connect() -> sqlite3.Connection:
    cfg = get_db_config()
    conn = sqlite3.connect(cfg.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r", encoding="utf-8") as f:
        schema_sql = f.read()

    with connect() as conn:
        conn.executescript(schema_sql)
        migrate_db(conn)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


def _index_exists(conn: sqlite3.Connection, index_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ? LIMIT 1",
        (index_name,),
    ).fetchone()
    return bool(row)


def migrate_db(conn: sqlite3.Connection) -> None:
    """Best-effort migrations for evolving the MVP schema.

    SQLite does not apply new columns when using CREATE TABLE IF NOT EXISTS.
    This function adds missing columns/tables/indexes in-place.
    """
    # weeks: question type + locking
    if "weeks" in {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}:
        cols = _table_columns(conn, "weeks")
        if "question_type" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN question_type TEXT NOT NULL DEFAULT 'free_text'")
        if "expires_at" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN expires_at TEXT")
        if "is_locked" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN is_locked INTEGER NOT NULL DEFAULT 0")
        if "locked_at" not in cols:
            conn.execute("ALTER TABLE weeks ADD COLUMN locked_at TEXT")

    # responses: structured fields + anonymous safety fields
    if "responses" in {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}:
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

    # Make duplicate submissions hard: one response per sid per week.
    # If legacy DB has duplicates with sid='legacy', this can fail; only create if safe.
    if not _index_exists(conn, "idx_responses_week_sid_unique"):
        try:
            conn.execute("CREATE UNIQUE INDEX idx_responses_week_sid_unique ON responses(week_id, sid)")
        except sqlite3.IntegrityError:
            # Fall back to non-unique index if existing data violates uniqueness.
            conn.execute("CREATE INDEX IF NOT EXISTS idx_responses_week_sid ON responses(week_id, sid)")

    conn.commit()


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
        conn.execute(
            """
            INSERT INTO weeks (week_start_date, question_text, question_type, expires_at, created_at, is_current)
            VALUES (?, ?, 'free_text', ?, ?, 1)
            """,
            (week_start, "What’s one small change that would improve your life right now?", week_expires_at_iso(week_start), now),
        )
        conn.commit()
