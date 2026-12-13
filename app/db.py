"""Postgres data-access layer (Neon). Single-user — no per-user scoping."""
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional, List, Any

from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row

import config

logger = logging.getLogger("shiftscrape")

_pool: Optional[ConnectionPool] = None


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
  id           SERIAL PRIMARY KEY,
  started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at  TIMESTAMPTZ,
  status       TEXT NOT NULL,
  changed      BOOLEAN NOT NULL DEFAULT false,
  error        TEXT
);

CREATE TABLE IF NOT EXISTS shifts (
  id           SERIAL PRIMARY KEY,
  run_id       INTEGER REFERENCES runs(id) ON DELETE CASCADE,
  week_index   INTEGER NOT NULL,
  week_date    TEXT NOT NULL,
  day_label    TEXT NOT NULL,
  raw_cell     TEXT,
  shift_time   TEXT,
  hours        NUMERIC,
  UNIQUE (run_id, week_index, week_date)
);

CREATE INDEX IF NOT EXISTS shifts_run_id_idx ON shifts(run_id);

CREATE TABLE IF NOT EXISTS state (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- Drop v2 multi-tenant artifacts if present (idempotent rollback to single-user).
ALTER TABLE runs   DROP COLUMN IF EXISTS user_id;
ALTER TABLE shifts DROP COLUMN IF EXISTS user_id;
DROP TABLE IF EXISTS tm_credentials CASCADE;
DROP TABLE IF EXISTS sessions CASCADE;
DROP TABLE IF EXISTS email_verify_tokens CASCADE;
DROP TABLE IF EXISTS users CASCADE;
"""


def init_pool() -> None:
    global _pool
    if _pool is not None:
        logger.info("DB pool already open; skipping init")
        return
    if not config.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set")
    _pool = ConnectionPool(
        conninfo=config.DATABASE_URL,
        min_size=1,
        max_size=4,
        open=True,
        kwargs={"row_factory": dict_row},
    )
    logger.info("DB pool opened")


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
        logger.info("DB pool closed")


@contextmanager
def get_conn() -> Iterator[Any]:
    if _pool is None:
        raise RuntimeError("DB pool is not initialised; call init_pool() first")
    with _pool.connection() as conn:
        conn.autocommit = False
        try:
            yield conn
        except Exception:
            logger.exception("DB operation failed; rolling back")
            raise


def init_schema() -> None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
    logger.info("DB schema initialised")


# ---- run lifecycle ----

def start_run() -> int:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO runs (status, changed) VALUES (%s, %s) RETURNING id",
                ("running", False),
            )
            row = cur.fetchone()
            run_id = int(row["id"])
    logger.info("Started run id=%s", run_id)
    return run_id


def finish_run(
    run_id: int,
    *,
    status: str,
    changed: bool,
    error: Optional[str] = None,
) -> None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE runs
                SET finished_at = now(),
                    status      = %s,
                    changed     = %s,
                    error       = %s
                WHERE id = %s
                """,
                (status, changed, error, run_id),
            )
    logger.info("Finished run id=%s status=%s changed=%s", run_id, status, changed)


def latest_successful_run() -> Optional[int]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM runs WHERE status = %s ORDER BY started_at DESC LIMIT 1",
                ("success",),
            )
            row = cur.fetchone()
    return int(row["id"]) if row else None


def latest_run() -> Optional[dict]:
    """Most recent run row (any status) — used by /status."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, started_at, finished_at, status, changed, error
                FROM runs
                ORDER BY started_at DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()
    return dict(row) if row else None


# ---- shift rows ----

@dataclass
class ShiftRow:
    week_index: int
    week_date: str
    day_label: str
    raw_cell: Optional[str]
    shift_time: Optional[str]
    hours: Optional[float]


def insert_shifts(run_id: int, shifts: List[ShiftRow]) -> None:
    if not shifts:
        return
    rows = [
        (run_id, s.week_index, s.week_date, s.day_label, s.raw_cell, s.shift_time, s.hours)
        for s in shifts
    ]
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO shifts
                    (run_id, week_index, week_date, day_label, raw_cell, shift_time, hours)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                rows,
            )
    logger.info("Inserted %d shifts for run id=%s", len(rows), run_id)


def get_shifts_for_run(run_id: int) -> List[ShiftRow]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT week_index, week_date, day_label, raw_cell, shift_time, hours
                FROM shifts
                WHERE run_id = %s
                ORDER BY week_index, id
                """,
                (run_id,),
            )
            rows = cur.fetchall()
    return [
        ShiftRow(
            week_index=int(r["week_index"]),
            week_date=r["week_date"],
            day_label=r["day_label"],
            raw_cell=r["raw_cell"],
            shift_time=r["shift_time"],
            hours=float(r["hours"]) if r["hours"] is not None else None,
        )
        for r in rows
    ]


def latest_successful_shifts() -> List[ShiftRow]:
    run_id = latest_successful_run()
    if run_id is None:
        return []
    return get_shifts_for_run(run_id)


# ---- state kv ----

def get_state(key: str) -> Optional[str]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM state WHERE key = %s", (key,))
            row = cur.fetchone()
    return row["value"] if row else None


def set_state(key: str, value: str) -> None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO state (key, value) VALUES (%s, %s)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """,
                (key, value),
            )
