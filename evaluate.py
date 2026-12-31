"""Runs every message in data/test_messages.json through the real pipeline
and compares the result with its `expected` block.

Starts from an empty, in-memory database and processes messages in file
order, since later ones (m13, m14) refer back to earlier ones (m01, m02).

This is a small, invented set. It shows the system works as designed, not
that it is accurate in real life. Run it a few times before trusting a
number, because the model can answer differently each time.
"""

import json
import sqlite3
import time
from pathlib import Path

import store
from checks import match_site, normalize_vehicle_id
from llm import extract_moves, filter_message
from pipeline import process

DATA_PATH = Path(__file__).parent / "data" / "test_messages.json"

DELAY_BETWEEN_MESSAGES_SECONDS = 3


def order_tuple(vehicle_id, pickup, delivery, move_date):
    return (
        normalize_vehicle_id(vehicle_id),
        match_site(pickup) or pickup,
        match_site(delivery) or delivery,
        move_date,
    )


def expected_order_tuples(expected):
    return {order_tuple(o["vehicle_id"], o["pickup"], o["delivery"], o["move_date"]) for o in expected["orders"]}


def actual_order_tuples(results):
    return {
        order_tuple(r["move"].vehicle_id, r["move"].pickup, r["move"].delivery, r["move"].move_date)
        for r in results
        if r["outcome"] == "order"
    }


def actual_review_codes(status, results):
    if status == "model_unavailable":
        return {"model_unavailable"}
    if status == "invalid_model_output":
        return {"invalid_model_output"}
    codes = set()
    for r in results:
        if r["outcome"] == "review":
            codes.update(r["codes"])
    return codes


def run():
    messages = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    conn = sqlite3.connect(":memory:")
    store.init_db(conn)

    orders_correct = []
    orders_wrong = []
    review_correct = []
    review_without_need = []
    requests_missed = []
    treated_as_request_by_mistake = []
    failures = []

    for index, message in enumerate(messages):
        if index > 0:
            time.sleep(DELAY_BETWEEN_MESSAGES_SECONDS)

        expected = message["expected"]
        exp_orders = expected_order_tuples(expected)
        exp_review = set(expected["review"])
        expected_is_request = bool(exp_orders) or bool(exp_review)

        result = process(conn, message, filter_message, extract_moves)
        status = result["status"]

        if not expected_is_request:
            if status != "not_a_request":
                treated_as_request_by_mistake.append(message)
                failures.append((message, expected, {"status": status}))
            continue

        if status == "not_a_request":
            requests_missed.append(message)
            failures.append((message, expected, {"status": status}))
            continue

        results = result.get("results", [])
        act_orders = actual_order_tuples(results)
        act_review = actual_review_codes(status, results)

        correct = act_orders & exp_orders
        wrong = act_orders - exp_orders
        missing = exp_orders - act_orders

        orders_correct.extend(correct)
        exp_vehicle_ids = {t[0] for t in exp_orders}
        for t in wrong:
            severity = 2 if t[0] not in exp_vehicle_ids else 1
            orders_wrong.append((message, t, severity))
        for t in missing:
            review_without_need.append((message, t))

        review_ok = True
        if exp_review:
            if act_review == exp_review:
                review_correct.append(message)
            else:
                review_ok = False
        elif act_review and not missing:
            review_ok = False

        if wrong or missing or not review_ok:
            failures.append((message, expected, {"status": status, "orders": sorted(act_orders), "review_codes": sorted(act_review)}))

    print_report(
        messages,
        orders_correct,
        orders_wrong,
        review_correct,
        review_without_need,
        requests_missed,
        treated_as_request_by_mistake,
        failures,
    )


def print_report(
    messages,
    orders_correct,
    orders_wrong,
    review_correct,
    review_without_need,
    requests_missed,
    treated_as_request_by_mistake,
    failures,
):
    print(f"Processed {len(messages)} messages.\n")

    print(f"Orders created correctly: {len(orders_correct)}")

    orders_wrong.sort(key=lambda entry: entry[2], reverse=True)
    print(f"\nOrders created wrongly: {len(orders_wrong)}")
    for message, order, severity in orders_wrong:
        kind = "should not have been an order at all" if severity == 2 else "order details do not match"
        print(f"  {message['id']}: {kind} -> {order}")

    print(f"\nSent to review correctly: {len(review_correct)}")

    print(f"\nSent to review without need: {len(review_without_need)}")
    for message, order in review_without_need:
        print(f"  {message['id']}: expected a clean order for {order}, did not get one")

    print(f"\nRequests missed (should have been a request): {len(requests_missed)}")
    for message in requests_missed:
        print(f"  {message['id']}")

    print(f"\nMessages treated as a request by mistake: {len(treated_as_request_by_mistake)}")
    for message in treated_as_request_by_mistake:
        print(f"  {message['id']}")

    print(f"\n--- Failures in detail ({len(failures)}) ---")
    for message, expected, actual in failures:
        print(f"\n{message['id']}: {message['text']}")
        print(f"  expected: {expected}")
        print(f"  actual:   {actual}")

    print("\nThis is a small, invented set. It shows the system works as designed, not that it is accurate in real life.")


if __name__ == "__main__":
    run()
