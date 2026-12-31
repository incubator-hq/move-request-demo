"""process(message): the flow, readable from top to bottom.

filter_fn and extract_fn are passed in rather than imported, so this module
never depends on a real model. Tests pass in fakes; app.py and evaluate.py
will pass in the real functions from llm.py.
"""

import sqlite3
from datetime import datetime

import store
from checks import check_message
from schema import Move

MAX_MOVES_PER_MESSAGE = 20


class ModelFormatError(Exception):
    """The model's output does not fit the expected format."""


class ModelUnavailableError(Exception):
    """The model call failed or timed out."""


def process(conn: sqlite3.Connection, message: dict, filter_fn, extract_fn) -> dict:
    message_id = message["id"]
    received_at = datetime.fromisoformat(message["received_at"])

    if store.message_already_processed(conn, message_id):
        store.log_step(conn, message_id, "receive", "already processed, skipped")
        return {"status": "already_processed"}

    store.save_message(conn, message)
    store.log_step(conn, message_id, "receive", "saved")

    try:
        is_request = filter_fn(message["text"], received_at)
    except ModelUnavailableError as error:
        store.log_step(conn, message_id, "filter", f"model unavailable: {error}")
        store.save_review(conn, message_id, Move(), ["model_unavailable"])
        return {"status": "model_unavailable"}

    if not is_request:
        store.log_step(conn, message_id, "filter", "not a request")
        return {"status": "not_a_request"}

    store.log_step(conn, message_id, "filter", "is a request")

    extracted = None
    previous_error = None
    for attempt in range(2):
        try:
            extracted = extract_fn(message["text"], received_at, previous_error=previous_error)
            break
        except ModelFormatError as error:
            previous_error = str(error)
            store.log_step(conn, message_id, "extract", f"bad format on attempt {attempt + 1}: {previous_error}")
        except ModelUnavailableError as error:
            store.log_step(conn, message_id, "extract", f"model unavailable: {error}")
            store.save_review(conn, message_id, Move(), ["model_unavailable"])
            return {"status": "model_unavailable"}

    if extracted is None:
        store.log_step(conn, message_id, "extract", "still invalid after retry")
        store.save_review(conn, message_id, Move(), ["invalid_model_output"])
        return {"status": "invalid_model_output"}

    store.log_step(conn, message_id, "extract", f"intent={extracted.intent}, moves={len(extracted.moves)}")

    if not extracted.moves:
        store.log_step(conn, message_id, "decide", "no moves found in the message, nothing created")
        return {"status": "processed", "summary_en": extracted.summary_en, "results": []}

    moves = extracted.moves[:MAX_MOVES_PER_MESSAGE]
    existing_vehicle_ids = store.get_existing_vehicle_ids(conn)
    codes_per_move = check_message(extracted.intent, moves, received_at, existing_vehicle_ids)

    results = []
    for move, codes in zip(moves, codes_per_move):
        if not codes:
            order_id = store.save_order(conn, message_id, move)
            store.log_step(conn, message_id, "decide", f"order created: {order_id}")
            results.append({"move": move, "outcome": "order", "order_id": order_id})
        else:
            review_id = store.save_review(conn, message_id, move, codes)
            store.log_step(conn, message_id, "decide", f"sent to review: {codes}")
            results.append({"move": move, "outcome": "review", "review_id": review_id, "codes": codes})

    return {"status": "processed", "summary_en": extracted.summary_en, "results": results}
