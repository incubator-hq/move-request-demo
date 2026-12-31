"""SQLite storage: messages, orders, reviews, log.

Every function takes an explicit connection. Nothing here opens or
remembers a connection on its own, so tests can use ":memory:" and the
real app can use a file, with no shared state between the two.
"""

import json
import sqlite3
from datetime import datetime

from checks import normalize_vehicle_id
from schema import Move

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    received_at TEXT NOT NULL,
    channel TEXT,
    sender TEXT,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    vehicle_id TEXT,
    pickup TEXT,
    delivery TEXT,
    move_date TEXT,
    contact TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    vehicle_id TEXT,
    pickup TEXT,
    delivery TEXT,
    move_date TEXT,
    date_text TEXT,
    contact TEXT,
    reason_codes TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    step TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
"""


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def message_already_processed(conn: sqlite3.Connection, message_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM messages WHERE id = ?", (message_id,)).fetchone()
    return row is not None


def save_message(conn: sqlite3.Connection, message: dict) -> None:
    conn.execute(
        "INSERT INTO messages (id, received_at, channel, sender, text) VALUES (?, ?, ?, ?, ?)",
        (message["id"], message["received_at"], message.get("channel"), message.get("sender"), message["text"]),
    )
    conn.commit()


def save_order(conn: sqlite3.Connection, message_id: str, move: Move) -> int:
    cursor = conn.execute(
        "INSERT INTO orders (message_id, vehicle_id, pickup, delivery, move_date, contact, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            message_id,
            move.vehicle_id,
            move.pickup,
            move.delivery,
            move.move_date,
            move.contact,
            datetime.now().isoformat(),
        ),
    )
    conn.commit()
    return cursor.lastrowid


def get_existing_vehicle_ids(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT vehicle_id FROM orders WHERE vehicle_id IS NOT NULL").fetchall()
    return {normalize_vehicle_id(row[0]) for row in rows}


def save_review(conn: sqlite3.Connection, message_id: str, move: Move, reason_codes: list[str]) -> int:
    cursor = conn.execute(
        "INSERT INTO reviews (message_id, vehicle_id, pickup, delivery, move_date, date_text, contact, "
        "reason_codes, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (
            message_id,
            move.vehicle_id,
            move.pickup,
            move.delivery,
            move.move_date,
            move.date_text,
            move.contact,
            json.dumps(reason_codes),
            datetime.now().isoformat(),
        ),
    )
    conn.commit()
    return cursor.lastrowid


def log_step(conn: sqlite3.Connection, message_id: str, step: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO log (message_id, step, detail, created_at) VALUES (?, ?, ?, ?)",
        (message_id, step, detail, datetime.now().isoformat()),
    )
    conn.commit()
