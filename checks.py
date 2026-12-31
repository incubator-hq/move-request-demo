"""The rules that decide if a move is safe to turn into an order.

No model calls and no database access here. Anything this module needs from
outside its own inputs (existing vehicle ids, the message's intent) is passed
in by the caller as plain data.
"""

import json
import re
from datetime import date, datetime, time
from pathlib import Path

from schema import Move

SITES_PATH = Path(__file__).parent / "data" / "sites.json"

RELATIVE_DATE_WORDS = {"today", "tomorrow", "hoy", "mañana", "pasado mañana"}

PLATE_LETTERS = "BCDFGHJKLMNPRSTVWXYZ"
PLATE_RE = re.compile(rf"^\d{{4}}[{PLATE_LETTERS}]{{3}}$")
VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

MAX_DAYS_AHEAD = 60


def _load_sites():
    sites = json.loads(SITES_PATH.read_text(encoding="utf-8"))
    lookup = {}
    for site in sites:
        lookup[site["name"].strip().lower()] = site["id"]
        for alias in site.get("aliases", []):
            lookup[alias.strip().lower()] = site["id"]
    return lookup


_SITE_LOOKUP = _load_sites()


def normalize_vehicle_id(vehicle_id: str) -> str:
    return vehicle_id.replace(" ", "").replace("-", "").upper()


def _is_valid_vehicle_id(normalized: str) -> bool:
    return bool(PLATE_RE.match(normalized) or VIN_RE.match(normalized))


def match_site(place: str) -> str | None:
    return _SITE_LOOKUP.get(place.strip().lower())


def _is_relative_date(date_text: str) -> bool:
    normalized = date_text.strip().lower()
    return any(re.search(rf"\b{re.escape(word)}\b", normalized) for word in RELATIVE_DATE_WORDS)


def check_move(move: Move, received_at: datetime, existing_vehicle_ids: set[str] = frozenset()) -> list[str]:
    codes = []
    today = received_at.date()

    normalized_vehicle_id = None
    if move.vehicle_id is None:
        codes.append("missing_vehicle_id")
    else:
        normalized_vehicle_id = normalize_vehicle_id(move.vehicle_id)
        if not _is_valid_vehicle_id(normalized_vehicle_id):
            codes.append("invalid_vehicle_id")

    pickup_site = None
    if move.pickup is None:
        codes.append("missing_pickup")
    else:
        pickup_site = match_site(move.pickup)

    delivery_site = None
    if move.delivery is None:
        codes.append("missing_delivery")
    else:
        delivery_site = match_site(move.delivery)

    if move.pickup is not None and move.delivery is not None:
        if pickup_site is None or delivery_site is None:
            codes.append("unknown_site")
        elif pickup_site == delivery_site:
            codes.append("same_site")

    if move.move_date is None:
        codes.append("missing_date")
    else:
        move_date = date.fromisoformat(move.move_date)
        if move_date < today:
            codes.append("date_in_past")
        if (move_date - date.today()).days > MAX_DAYS_AHEAD:
            codes.append("date_too_far")
        if received_at.time() < time(5, 0) and move.date_text and _is_relative_date(move.date_text):
            codes.append("ambiguous_date")

    if normalized_vehicle_id is not None and normalized_vehicle_id in existing_vehicle_ids:
        codes.append("possible_duplicate")

    return codes


def check_message(
    intent: str,
    moves: list[Move],
    received_at: datetime,
    existing_vehicle_ids: set[str] = frozenset(),
) -> list[list[str]]:
    if intent == "change_request":
        return [["change_to_existing_order"] for _ in moves]
    return [check_move(move, received_at, existing_vehicle_ids) for move in moves]
