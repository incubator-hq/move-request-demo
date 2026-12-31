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


def get_message(conn: sqlite3.Connection, message_id: str) -> dict:
    columns = ["id", "received_at", "channel", "sender", "text"]
    row = conn.execute(
        f"SELECT {', '.join(columns)} FROM messages WHERE id = ?", (message_id,)
    ).fetchone()
    return dict(zip(columns, row)) if row else None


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


def reset_all(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM log")
    conn.execute("DELETE FROM reviews")
    conn.execute("DELETE FROM orders")
    conn.execute("DELETE FROM messages")
    conn.commit()


def list_orders(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, message_id, vehicle_id, pickup, delivery, move_date, contact, created_at "
        "FROM orders ORDER BY id DESC"
    ).fetchall()
    columns = ["id", "message_id", "vehicle_id", "pickup", "delivery", "move_date", "contact", "created_at"]
    return [dict(zip(columns, row)) for row in rows]


def get_latest_order_for_vehicle(conn: sqlite3.Connection, vehicle_id: str) -> dict:
    target = normalize_vehicle_id(vehicle_id)
    for order in list_orders(conn):
        if order["vehicle_id"] and normalize_vehicle_id(order["vehicle_id"]) == target:
            return order
    return None


def list_reviews(conn: sqlite3.Connection, status: str = None) -> list[dict]:
    columns = [
        "id", "message_id", "vehicle_id", "pickup", "delivery",
        "move_date", "date_text", "contact", "reason_codes", "status", "created_at",
    ]
    query = f"SELECT {', '.join(columns)} FROM reviews"
    params = ()
    if status:
        query += " WHERE status = ?"
        params = (status,)
    query += " ORDER BY id DESC"
    rows = conn.execute(query, params).fetchall()
    results = []
    for row in rows:
        entry = dict(zip(columns, row))
        entry["reason_codes"] = json.loads(entry["reason_codes"])
        results.append(entry)
    return results


def list_log(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, message_id, step, detail, created_at FROM log ORDER BY id DESC"
    ).fetchall()
    columns = ["id", "message_id", "step", "detail", "created_at"]
    return [dict(zip(columns, row)) for row in rows]


def approve_review(
    conn: sqlite3.Connection,
    review_id: int,
    vehicle_id: str,
    pickup: str,
    delivery: str,
    move_date: str,
    contact: str,
) -> int:
    row = conn.execute("SELECT message_id FROM reviews WHERE id = ?", (review_id,)).fetchone()
    message_id = row[0]
    cursor = conn.execute(
        "INSERT INTO orders (message_id, vehicle_id, pickup, delivery, move_date, contact, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (message_id, vehicle_id, pickup, delivery, move_date, contact, datetime.now().isoformat()),
    )
    conn.execute("UPDATE reviews SET status = 'approved' WHERE id = ?", (review_id,))
    conn.commit()
    log_step(
        conn,
        message_id,
        "review",
        f"a person approved review {review_id}, order created: {cursor.lastrowid}",
    )
    return cursor.lastrowid


def reject_review(conn: sqlite3.Connection, review_id: int) -> None:
    row = conn.execute("SELECT message_id FROM reviews WHERE id = ?", (review_id,)).fetchone()
    message_id = row[0]
    conn.execute("UPDATE reviews SET status = 'rejected' WHERE id = ?", (review_id,))
    conn.commit()
    log_step(conn, message_id, "review", f"a person rejected review {review_id}")
