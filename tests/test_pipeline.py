import sqlite3

import pytest

import store
from pipeline import ModelFormatError, ModelUnavailableError, process
from schema import ExtractedMessage, Move


@pytest.fixture
def conn():
    conn = sqlite3.connect(":memory:")
    store.init_db(conn)
    return conn


def make_message(message_id="m01", text="move 4821 KLM from Getafe to Valencia on Thursday"):
    return {
        "id": message_id,
        "received_at": "2027-01-04T10:00:00",
        "channel": "email",
        "sender": "laura",
        "text": text,
    }


def always_a_request(text, received_at):
    return True


def never_a_request(text, received_at):
    return False


def extract_one_clean_move(text, received_at, previous_error=None):
    return ExtractedMessage(
        intent="new_request",
        summary_en="Move a car.",
        moves=[Move(vehicle_id="4821 KLM", pickup="Getafe", delivery="Valencia", move_date="2027-01-07", date_text="Thursday")],
    )


def test_processing_the_same_message_twice_creates_one_order(conn):
    message = make_message()
    process(conn, message, always_a_request, extract_one_clean_move)
    result = process(conn, message, always_a_request, extract_one_clean_move)

    assert result == {"status": "already_processed"}
    orders = conn.execute("SELECT * FROM orders").fetchall()
    assert len(orders) == 1


def test_not_a_request_stops_with_no_order_or_review(conn):
    result = process(conn, make_message(), never_a_request, extract_one_clean_move)

    assert result == {"status": "not_a_request"}
    assert conn.execute("SELECT * FROM orders").fetchall() == []
    assert conn.execute("SELECT * FROM reviews").fetchall() == []


def test_bad_format_is_retried_once_then_succeeds(conn):
    calls = []

    def extract_fails_then_succeeds(text, received_at, previous_error=None):
        calls.append(previous_error)
        if len(calls) == 1:
            raise ModelFormatError("missing required field")
        return extract_one_clean_move(text, received_at, previous_error)

    result = process(conn, make_message(), always_a_request, extract_fails_then_succeeds)

    assert len(calls) == 2
    assert calls[0] is None
    assert calls[1] == "missing required field"
    assert result["status"] == "processed"
    assert conn.execute("SELECT * FROM orders").fetchall() != []


def test_bad_format_twice_ends_in_review_as_invalid_model_output(conn):
    def extract_always_fails(text, received_at, previous_error=None):
        raise ModelFormatError("still not valid JSON")

    result = process(conn, make_message(), always_a_request, extract_always_fails)

    assert result == {"status": "invalid_model_output"}
    reviews = conn.execute("SELECT reason_codes FROM reviews").fetchall()
    assert len(reviews) == 1
    assert "invalid_model_output" in reviews[0][0]


def test_model_unavailable_during_filter_ends_in_review_with_no_retry(conn):
    def filter_unavailable(text, received_at):
        raise ModelUnavailableError("timed out")

    result = process(conn, make_message(), filter_unavailable, extract_one_clean_move)

    assert result == {"status": "model_unavailable"}
    reviews = conn.execute("SELECT reason_codes FROM reviews").fetchall()
    assert len(reviews) == 1
    assert "model_unavailable" in reviews[0][0]


def test_model_unavailable_during_extract_ends_in_review_with_no_retry(conn):
    calls = []

    def extract_unavailable(text, received_at, previous_error=None):
        calls.append(previous_error)
        raise ModelUnavailableError("connection reset")

    result = process(conn, make_message(), always_a_request, extract_unavailable)

    assert result == {"status": "model_unavailable"}
    assert len(calls) == 1


def test_one_complete_move_and_one_incomplete_move_split_between_order_and_review(conn):
    def extract_two_moves(text, received_at, previous_error=None):
        return ExtractedMessage(
            intent="new_request",
            summary_en="Move two cars.",
            moves=[
                Move(vehicle_id="5081 RST", pickup="Sevilla", delivery="Getafe", move_date="2027-01-08", date_text="Friday"),
                Move(vehicle_id=None, pickup="Sevilla", delivery="Getafe", move_date="2027-01-08", date_text="Friday"),
            ],
        )

    result = process(conn, make_message(), always_a_request, extract_two_moves)

    assert result["status"] == "processed"
    outcomes = [r["outcome"] for r in result["results"]]
    assert outcomes == ["order", "review"]
    assert result["results"][1]["codes"] == ["missing_vehicle_id"]


def test_change_request_goes_to_review_without_touching_the_existing_order(conn):
    process(conn, make_message("m01"), always_a_request, extract_one_clean_move)

    def extract_a_change(text, received_at, previous_error=None):
        return ExtractedMessage(
            intent="change_request",
            summary_en="Change the date.",
            moves=[Move(vehicle_id="4821 KLM", pickup="Getafe", delivery="Valencia", move_date="2027-01-08", date_text="Friday")],
        )

    result = process(conn, make_message("m13", "the 4821 KLM should go Friday, not Thursday"), always_a_request, extract_a_change)

    assert result["results"][0]["codes"] == ["change_to_existing_order"]
    orders = conn.execute("SELECT move_date FROM orders").fetchall()
    assert orders == [("2027-01-07",)]


def test_possible_duplicate_detected_across_two_messages(conn):
    process(conn, make_message("m01"), always_a_request, extract_one_clean_move)
    result = process(conn, make_message("m99"), always_a_request, extract_one_clean_move)

    assert result["results"][0]["outcome"] == "review"
    assert result["results"][0]["codes"] == ["possible_duplicate"]


def test_a_message_with_no_moves_creates_nothing_but_is_logged(conn):
    def extract_no_moves(text, received_at, previous_error=None):
        return ExtractedMessage(intent="other", summary_en="Asking about a car, no move requested.", moves=[])

    result = process(conn, make_message(), always_a_request, extract_no_moves)

    assert result["status"] == "processed"
    assert result["results"] == []
    assert conn.execute("SELECT * FROM orders").fetchall() == []
    assert conn.execute("SELECT * FROM reviews").fetchall() == []

    details = [row[0] for row in conn.execute("SELECT detail FROM log WHERE step = 'decide'").fetchall()]
    assert details == ["no moves found in the message, nothing created"]


def test_approving_a_review_is_written_to_the_log(conn):
    def extract_missing_date(text, received_at, previous_error=None):
        return ExtractedMessage(
            intent="new_request",
            summary_en="Move a car, no date given.",
            moves=[Move(vehicle_id="4821 KLM", pickup="Getafe", delivery="Valencia", move_date=None)],
        )

    process(conn, make_message(), always_a_request, extract_missing_date)
    review_id = store.list_reviews(conn, status="open")[0]["id"]
    store.approve_review(conn, review_id, "4821 KLM", "Getafe", "Valencia", "2027-01-07", "Marta")

    details = [row[0] for row in conn.execute("SELECT detail FROM log WHERE step = 'review'").fetchall()]
    assert details == [f"a person approved review {review_id}, order created: 1"]
