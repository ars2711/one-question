"""Hard reset the local SQLite database.

This drops all user tables and recreates schema from `backend/schema.sql`.

Usage:
  python -m backend.reset_db

Respects `DB_PATH` env var (defaults to backend/one_honest_question.sqlite).
"""

from __future__ import annotations

import sqlite3

from backend import db


def reset_db() -> str:
    cfg = db.get_db_config()

    # Drop all user tables in-place. This avoids needing to delete the file
    # (which can fail on Windows if another process holds an open handle).
    conn = sqlite3.connect(cfg.db_path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = OFF")

        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        table_names = [r["name"] for r in rows]

        for name in table_names:
            conn.execute(f'DROP TABLE IF EXISTS "{name}"')

        conn.commit()
    finally:
        conn.close()

    db.init_db()
    db.ensure_seed_week()
    return cfg.db_path


if __name__ == "__main__":
    path = reset_db()
    print(f"DB reset OK: {path}")
