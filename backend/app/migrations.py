"""Versioned database schema changes, applied automatically at startup.

`create_all` only creates missing tables; it never changes a table that already exists. So a
change to an existing table (new column, new index, data fix) is added here as the next
numbered step. Each step runs once per database and is recorded in `schema_version`.

Rules for a new step:
  * append it with the next version number; never edit or renumber a released step;
  * it must also be safe on a brand-new database, where `create_all` has already built the
    table from the current models (use `add_column`, which skips existing columns).

Example (a new nullable column on people):

    (2, "people.work_location", lambda conn: add_column(
        conn, "people", "work_location", "VARCHAR(10) NOT NULL DEFAULT 'outside'")),
"""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from .db import Base

log = logging.getLogger("netkom.migrations")
_PG_LOCK_ID = 7240011  # any constant: serialises startup of several API processes on PostgreSQL


def add_column(conn: Connection, table: str, column: str, ddl: str) -> None:
    """ALTER TABLE ... ADD COLUMN, unless the column is already there."""
    if column not in {c["name"] for c in inspect(conn).get_columns(table)}:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


def _sites_shifts_checkout(conn: Connection) -> None:
    # New tables (sites, shifts, holidays, leaves) come from create_all; these are new columns.
    add_column(conn, "people", "site_id", "INTEGER REFERENCES sites(id) ON DELETE SET NULL")
    add_column(conn, "people", "shift_id", "INTEGER REFERENCES shifts(id) ON DELETE SET NULL")
    add_column(conn, "attendance", "check_out", "TIMESTAMP")
    add_column(conn, "attendance", "check_out_source", "VARCHAR(20)")
    add_column(conn, "attendance", "site_id", "INTEGER REFERENCES sites(id) ON DELETE SET NULL")
    add_column(conn, "attendance", "location", "JSON")
    add_column(conn, "attendance", "liveness", "VARCHAR(20)")


def _site_rules(conn: Connection) -> None:
    # app_settings comes from create_all.
    add_column(conn, "sites", "proof", "VARCHAR(10)")
    add_column(conn, "sites", "ppe_required", "JSON")


def _bot_features(conn: Connection) -> None:
    # bot_messages comes from create_all.
    add_column(conn, "attendance", "proof_in", "VARCHAR(120)")
    add_column(conn, "attendance", "proof_out", "VARCHAR(120)")
    add_column(conn, "people", "remind_in", "VARCHAR(5)")
    add_column(conn, "people", "remind_out", "VARCHAR(5)")
    add_column(conn, "leaves", "status", "VARCHAR(10) NOT NULL DEFAULT 'approved'")
    add_column(conn, "leaves", "source", "VARCHAR(20)")


def _chat_media(conn: Connection) -> None:
    # chat_messages comes from create_all (a database made before this step has it without media).
    add_column(conn, "chat_messages", "media", "VARCHAR(120)")


MIGRATIONS = [
    (1, "baseline: schema of December 2026 (people, embeddings, attendance, users, login_failures)",
     lambda conn: None),
    (2, "sites, shifts, check-out, location and liveness columns", _sites_shifts_checkout),
    (3, "per-site proof (video/photo) and required PPE", _site_rules),
    (4, "proof photos/videos, reminder times, leave requests", _bot_features),
    (5, "photos and videos on the Chats page", _chat_media),
    (6, "WhatsApp answer to requests from unregistered numbers", lambda conn: (
        add_column(conn, "guest_requests", "reply", "VARCHAR(500)"),
        add_column(conn, "guest_requests", "reply_sent_at", "TIMESTAMP"))),
]


def run(engine: Engine, migrations=MIGRATIONS) -> list[int]:
    """Create missing tables, then apply pending steps. Returns the versions applied now."""
    applied = []
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            # Held until this transaction ends, so only one worker/container migrates at a time.
            conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _PG_LOCK_ID})
        Base.metadata.create_all(conn)
        conn.execute(text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, "
                          "description VARCHAR(200), applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"))
        done = {v for (v,) in conn.execute(text("SELECT version FROM schema_version"))}
        for version, description, step in sorted(migrations, key=lambda m: m[0]):
            if version in done:
                continue
            log.info("Applying database migration %s: %s", version, description)
            step(conn)
            conn.execute(text("INSERT INTO schema_version (version, description) VALUES (:v, :d)"),
                         {"v": version, "d": description[:200]})
            applied.append(version)
    return applied
