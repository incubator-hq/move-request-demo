"""Streamlit screen: paste or pick a message, process it, see the result,
and work the Orders / Review / Log tabs. Every button re-runs this whole
script top to bottom, which is why the database connection is opened fresh
each time (cheap for SQLite) instead of being kept across reruns.
"""

import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

import streamlit as st

import llm
import store
from checks import check_move
from pipeline import ModelUnavailableError, process
from schema import Move

DB_PATH = Path(__file__).parent / "demo.db"
TEST_MESSAGES_PATH = Path(__file__).parent / "data" / "test_messages.json"

REASON_TEXT = {
    "missing_vehicle_id": "No plate or VIN was given.",
    "invalid_vehicle_id": "The vehicle id given is not a valid plate or VIN format.",
    "missing_pickup": "No pickup location was given.",
    "missing_delivery": "No delivery location was given.",
    "missing_date": "No date was given.",
    "unknown_site": "The pickup or delivery location is not one of our known sites.",
    "same_site": "Pickup and delivery are the same place.",
    "date_in_past": "The date given has already passed.",
    "date_too_far": "The date is more than 60 days after the message arrived.",
    "ambiguous_date": "The message arrived just after midnight and uses a relative date, so the exact day is unclear.",
    "possible_duplicate": "This vehicle already has an open order.",
    "change_to_existing_order": "This looks like a change to an order that already exists. Changes are never applied automatically.",
    "invalid_model_output": "The extraction did not come back in the right format, even after one retry.",
    "model_unavailable": "The model could not be reached.",
}

DRAFT_QUESTIONS = {
    "missing_vehicle_id": "Which vehicle (plate or VIN) should we move?",
    "invalid_vehicle_id": "The vehicle id you gave does not look like a valid plate or VIN. Could you confirm it?",
    "missing_pickup": "Where should we pick up the vehicle?",
    "missing_delivery": "Where should we deliver the vehicle?",
    "missing_date": "What date should this move happen?",
    "unknown_site": "We do not recognize one of the locations you mentioned. Could you confirm it?",
    "same_site": "Pickup and delivery look like the same place. Could you confirm?",
    "date_in_past": "The date you gave has already passed. Could you confirm the date?",
    "date_too_far": "The date you gave is more than 60 days away. Could you confirm it?",
    "ambiguous_date": "Could you confirm the exact date? It was not clear from your message.",
    "possible_duplicate": "This vehicle already has an order. Is this meant to be a new, separate request?",
}


@st.cache_resource
def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    store.init_db(conn)
    return conn


@st.cache_data
def load_test_messages() -> list[dict]:
    return json.loads(TEST_MESSAGES_PATH.read_text(encoding="utf-8"))


def fake_filter(text: str, received_at: datetime) -> bool:
    raise ModelUnavailableError("Simulated model failure (switch is on)")


def fake_extract(text: str, received_at: datetime, previous_error: str = None):
    raise ModelUnavailableError("Simulated model failure (switch is on)")


def draft_question(codes: list[str]) -> str:
    questions = [DRAFT_QUESTIONS[c] for c in codes if c in DRAFT_QUESTIONS]
    return " ".join(questions)


def run_message(conn, message: dict, simulate_failure: bool) -> dict:
    filter_fn, extract_fn = (fake_filter, fake_extract) if simulate_failure else (llm.filter_message, llm.extract_moves)
    before = llm.get_usage_totals()["total_tokens"]
    result = process(conn, message, filter_fn, extract_fn)
    after = llm.get_usage_totals()["total_tokens"]
    st.session_state.setdefault("tokens_by_message", {})[message["id"]] = after - before
    return result


def render_result(message: dict, result: dict) -> None:
    status = result["status"]

    if status == "already_processed":
        st.info(f"Message `{message['id']}` was already processed before. Nothing new was created.")
        return

    if status == "not_a_request":
        st.info("Not recognized as a move request, or a change to one. Nothing was created.")
        return

    if status in ("model_unavailable", "invalid_model_output"):
        st.warning(f"**Needs review:** {REASON_TEXT[status]}")
        return

    st.write(f"**Summary:** {result['summary_en']}")

    if not result["results"]:
        st.info(
            "No vehicle moves could be read from this message, so nothing was created. "
            "The message and this outcome are in the Log."
        )
        return

    for item in result["results"]:
        move = item["move"]
        with st.container(border=True):
            st.write(f"**{move.vehicle_id or '(no vehicle id)'}**: {move.pickup or '?'} to {move.delivery or '?'}, {move.move_date or '?'}")
            if item["outcome"] == "order":
                st.success("Order created")
            else:
                reasons = "\n".join(f"- {REASON_TEXT.get(code, code)}" for code in item["codes"])
                st.warning(f"**Needs review**\n\n{reasons}")
                question = draft_question(item["codes"])
                if question:
                    st.caption(f"Drafted question for the sender: \"{question}\"")


def render_header() -> None:
    st.markdown(
        """
        <div style="background-color:#1C2B33; padding: 1.1rem 1.5rem; border-radius: 8px;
                    margin-bottom: 1.2rem; display:flex; align-items:center; gap:0.6rem;">
            <span style="font-size:1.8rem;">&#128667;</span>
            <div>
                <div style="color:#FFFFFF; font-size:1.35rem; font-weight:700; line-height:1.2;">
                    Move Request to Order
                </div>
                <div style="color:#C9611A; font-size:0.85rem; font-weight:600; letter-spacing:0.04em;">
                    VEHICLE LOGISTICS OPERATIONS DEMO
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def main():
    st.set_page_config(page_title="Move Request to Order: Demo", page_icon="\U0001F69A", layout="wide")
    render_header()

    conn = get_connection()
    test_messages = load_test_messages()

    with st.sidebar:
        st.subheader("\U0001F6E0 Rehearsal tools")
        confirm_reset = st.checkbox("Yes, delete all orders, reviews, and log entries")
        if st.button("Reset demo data", disabled=not confirm_reset):
            store.reset_all(conn)
            st.session_state.pop("last_message", None)
            st.session_state.pop("last_result", None)
            st.session_state.pop("tokens_by_message", None)
            st.rerun()
        st.divider()
        st.caption("Reminder: process m01 before trying m13, which is a correction to the order from m01.")

    left, right = st.columns(2)

    with left:
        st.subheader("\U0001F4E8 Message")

        options = ["(type your own)"] + [f"{m['id']} - {m['tests']}" for m in test_messages]
        selected = st.selectbox("Pick a test message, or write your own", options)

        chosen = None
        default_text = ""
        if selected != "(type your own)":
            chosen = test_messages[options.index(selected) - 1]
            default_text = chosen["text"]

        text = st.text_area("Message text", value=default_text, height=160, key=f"text_{selected}")

        simulate_failure = st.toggle("Simulate model failure")

        process_clicked = st.button("Process", type="primary")

    with right:
        st.subheader("\U0001F9FE Result")

        if process_clicked:
            if chosen is not None:
                message = {
                    "id": chosen["id"],
                    "received_at": chosen["received_at"],
                    "channel": chosen.get("channel"),
                    "sender": chosen.get("sender"),
                    "text": text,
                }
            else:
                message = {
                    "id": f"manual-{uuid.uuid4().hex[:8]}",
                    "received_at": datetime.now().isoformat(),
                    "channel": "manual",
                    "sender": "coordinator",
                    "text": text,
                }
            result = run_message(conn, message, simulate_failure)
            st.session_state["last_message"] = message
            st.session_state["last_result"] = result

        if "last_result" in st.session_state:
            render_result(st.session_state["last_message"], st.session_state["last_result"])
            tokens = st.session_state.get("tokens_by_message", {}).get(st.session_state["last_message"]["id"])
            if tokens:
                st.caption(f"Tokens used for this message: {tokens}")
        else:
            st.caption("Nothing processed yet.")

    tab_orders, tab_review, tab_log = st.tabs(["\U0001F4E6 Orders", "\U0001F50D Review", "\U0001F4CB Log"])

    with tab_orders:
        orders = store.list_orders(conn)
        if orders:
            st.dataframe(orders, width="stretch", hide_index=True)
        else:
            st.caption("No orders yet.")

    with tab_review:
        reviews = store.list_reviews(conn, status="open")
        if not reviews:
            st.caption("Nothing waiting for review.")
        for review in reviews:
            with st.container(border=True):
                st.write(f"Message `{review['message_id']}`, reasons: {', '.join(review['reason_codes'])}")

                original = store.get_message(conn, review["message_id"])
                if original:
                    st.text_area(
                        "Original message",
                        value=original["text"],
                        height=80,
                        disabled=True,
                        key=f"orig_{review['id']}",
                    )

                existing_order = store.get_latest_order_for_vehicle(conn, review["vehicle_id"]) if review["vehicle_id"] else None
                if existing_order:
                    st.caption(
                        "Pickup, delivery, and contact below are pre-filled from this vehicle's existing order. "
                        "The message did not repeat them, so check them before approving."
                    )

                def prefilled(field):
                    if review[field]:
                        return review[field]
                    if existing_order:
                        return existing_order.get(field) or ""
                    return ""

                cols = st.columns(5)
                vehicle_id = cols[0].text_input("Vehicle id", value=prefilled("vehicle_id"), key=f"v_{review['id']}")
                pickup = cols[1].text_input("Pickup", value=prefilled("pickup"), key=f"p_{review['id']}")
                delivery = cols[2].text_input("Delivery", value=prefilled("delivery"), key=f"d_{review['id']}")
                move_date = cols[3].text_input("Date (ISO)", value=prefilled("move_date"), key=f"m_{review['id']}")
                contact = cols[4].text_input("Contact", value=prefilled("contact"), key=f"c_{review['id']}")

                approve_col, reject_col = st.columns(2)
                if approve_col.button("Fix and approve", key=f"approve_{review['id']}"):
                    try:
                        candidate = Move(
                            vehicle_id=vehicle_id or None,
                            pickup=pickup or None,
                            delivery=delivery or None,
                            move_date=move_date or None,
                            date_text=review["date_text"],
                            contact=contact or None,
                        )
                    except ValueError as error:
                        st.error(f"That is not valid yet: {error}")
                        candidate = None

                    if candidate is not None:
                        received_at = datetime.fromisoformat(original["received_at"])
                        existing_vehicle_ids = store.get_existing_vehicle_ids(conn)
                        codes = check_move(candidate, received_at, existing_vehicle_ids)
                        if codes:
                            reasons = ", ".join(REASON_TEXT.get(c, c) for c in codes)
                            st.error(f"Still not valid, so not approved: {reasons}")
                        else:
                            store.approve_review(conn, review["id"], vehicle_id, pickup, delivery, move_date, contact)
                            st.rerun()
                if reject_col.button("Reject", key=f"reject_{review['id']}"):
                    store.reject_review(conn, review["id"])
                    st.rerun()

    with tab_log:
        st.caption("Token counts are only tracked for messages processed in this browser session.")
        log_rows = store.list_log(conn)
        tokens_by_message = st.session_state.get("tokens_by_message", {})
        for row in log_rows:
            tokens = tokens_by_message.get(row["message_id"])
            row["tokens"] = str(tokens) if tokens is not None else ""
        if log_rows:
            st.dataframe(log_rows, width="stretch", hide_index=True)
        else:
            st.caption("No log entries yet.")


if __name__ == "__main__":
    main()
