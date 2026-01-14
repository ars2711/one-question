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
        ensure_question_pool_seed(conn)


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
        except sqlite3.IntegrityError:
            # Fall back to non-unique index if existing data violates uniqueness.
            conn.execute("CREATE INDEX IF NOT EXISTS idx_responses_week_sid ON responses(week_id, sid)")

    conn.commit()


def ensure_question_pool_seed(conn: sqlite3.Connection) -> None:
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
        week_id = int(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])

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
