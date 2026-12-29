#!/usr/bin/env python3
"""SQLite-хранилище состояния бота, каналов, ролей, тикетов и заявок EXPLOSIVE RUST."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "bot_data.db"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verified_users (
            discord_id INTEGER PRIMARY KEY,
            discord_tag TEXT NOT NULL,
            code TEXT NOT NULL,
            verified_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bot_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tickets (
            channel_id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            subject TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            claimed_by INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS applications (
            message_id INTEGER PRIMARY KEY,
            app_type TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            decided_by INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


db = init_db()


def get_state(key: str, default: str = "") -> str:
    row = db.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_state(key: str, value: Any) -> None:
    db.execute("INSERT OR REPLACE INTO bot_state(key, value) VALUES (?, ?)", (key, str(value)))
    db.commit()


def get_int_state(key: str, fallback: int = 0) -> int:
    raw = get_state(key, "")
    if raw.isdigit():
        return int(raw)
    return fallback


def save_verified_user(discord_id: int, discord_tag: str, code: str) -> None:
    db.execute(
        "INSERT OR REPLACE INTO verified_users(discord_id, discord_tag, code, verified_at) VALUES (?, ?, ?, ?)",
        (discord_id, discord_tag, code, utc_now_iso()),
    )
    db.commit()


def create_ticket_record(channel_id: int, user_id: int, category: str, subject: str) -> None:
    db.execute(
        """
        INSERT OR REPLACE INTO tickets(channel_id, user_id, category, subject, status, claimed_by, created_at)
        VALUES (?, ?, ?, ?, 'open', NULL, ?)
        """,
        (channel_id, user_id, category, subject, utc_now_iso()),
    )
    db.commit()


def get_ticket_record(channel_id: int) -> Optional[dict]:
    row = db.execute("SELECT * FROM tickets WHERE channel_id = ?", (channel_id,)).fetchone()
    return dict(row) if row else None


def get_user_open_ticket(user_id: int) -> Optional[dict]:
    row = db.execute(
        "SELECT * FROM tickets WHERE user_id = ? AND status = 'open' ORDER BY created_at DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def claim_ticket_record(channel_id: int, staff_id: int) -> None:
    db.execute("UPDATE tickets SET claimed_by = ? WHERE channel_id = ?", (staff_id, channel_id))
    db.commit()


def close_ticket_record(channel_id: int) -> None:
    db.execute("UPDATE tickets SET status = 'closed' WHERE channel_id = ?", (channel_id,))
    db.commit()


def create_application_record(message_id: int, app_type: str, user_id: int, payload: dict) -> None:
    db.execute(
        """
        INSERT OR REPLACE INTO applications(message_id, app_type, user_id, payload_json, status, decided_by, created_at)
        VALUES (?, ?, ?, ?, 'pending', NULL, ?)
        """,
        (message_id, app_type, user_id, json.dumps(payload, ensure_ascii=False), utc_now_iso()),
    )
    db.commit()


def get_application_record(message_id: int) -> Optional[dict]:
    row = db.execute("SELECT * FROM applications WHERE message_id = ?", (message_id,)).fetchone()
    if not row:
        return None
    data = dict(row)
    try:
        data["payload"] = json.loads(data["payload_json"])
    except Exception:
        data["payload"] = {}
    return data


def set_application_status(message_id: int, status: str, decided_by: int) -> None:
    db.execute(
        "UPDATE applications SET status = ?, decided_by = ? WHERE message_id = ?",
        (status, decided_by, message_id),
    )
    db.commit()
