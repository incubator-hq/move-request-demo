from datetime import datetime

from checks import check_message, check_move
from schema import Move


def clean_move(**overrides):
    defaults = dict(
        vehicle_id="4821 KLM",
        pickup="Getafe",
        delivery="Valencia",
        move_date="2027-01-07",
        date_text="Thursday",
    )
    defaults.update(overrides)
    return Move(**defaults)


RECEIVED_AT = datetime(2027, 1, 4, 10, 0, 0)


def test_clean_move_has_no_codes():
    assert check_move(clean_move(), RECEIVED_AT) == []


def test_missing_vehicle_id():
    move = clean_move(vehicle_id=None)
    assert check_move(move, RECEIVED_AT) == ["missing_vehicle_id"]


def test_invalid_vehicle_id_wrong_format():
    move = clean_move(vehicle_id="12345 AB")
    assert check_move(move, RECEIVED_AT) == ["invalid_vehicle_id"]


def test_valid_vin_is_accepted():
    move = clean_move(vehicle_id="VSSZZZ00000000017")
    assert check_move(move, RECEIVED_AT) == []


def test_vehicle_id_normalization_ignores_case_hyphens_and_spaces():
    move = clean_move(vehicle_id="2043-lmn")
    assert check_move(move, RECEIVED_AT) == []


def test_missing_pickup():
    move = clean_move(pickup=None)
    assert check_move(move, RECEIVED_AT) == ["missing_pickup"]


def test_missing_delivery():
    move = clean_move(delivery=None)
    assert check_move(move, RECEIVED_AT) == ["missing_delivery"]


def test_unknown_site():
    move = clean_move(delivery="Cuenca")
    assert check_move(move, RECEIVED_AT) == ["unknown_site"]


def test_same_site():
    move = clean_move(pickup="Valencia", delivery="Valencia")
    assert check_move(move, RECEIVED_AT) == ["same_site"]


def test_missing_date():
    move = clean_move(move_date=None)
    assert check_move(move, RECEIVED_AT) == ["missing_date"]


def test_date_in_past():
    move = clean_move(move_date="2027-01-02")
    assert check_move(move, RECEIVED_AT) == ["date_in_past"]


def test_ambiguous_date_triggers_just_after_midnight():
    received_at = datetime(2027, 1, 5, 0, 20, 0)
    move = clean_move(move_date="2027-01-06", date_text="tomorrow")
    assert check_move(move, received_at) == ["ambiguous_date"]


def test_ambiguous_date_does_not_trigger_during_the_day():
    received_at = datetime(2027, 1, 5, 11, 0, 0)
    move = clean_move(move_date="2027-01-06", date_text="tomorrow")
    assert check_move(move, received_at) == []


def test_ambiguous_date_does_not_trigger_for_a_named_weekday():
    received_at = datetime(2027, 1, 5, 0, 20, 0)
    move = clean_move(move_date="2027-01-07", date_text="Thursday")
    assert check_move(move, received_at) == []


def test_ambiguous_date_triggers_when_the_relative_word_has_extra_text_around_it():
    received_at = datetime(2027, 1, 5, 0, 20, 0)
    move = clean_move(move_date="2027-01-06", date_text="tomorrow morning")
    assert check_move(move, received_at) == ["ambiguous_date"]


def test_possible_duplicate():
    move = clean_move(vehicle_id="7350 BCD")
    assert check_move(move, RECEIVED_AT, existing_vehicle_ids={"7350BCD"}) == ["possible_duplicate"]


def test_change_to_existing_order_fires_alone_even_with_missing_fields():
    move = clean_move(move_date=None)
    result = check_message("change_request", [move], RECEIVED_AT)
    assert result == [["change_to_existing_order"]]


def test_new_request_runs_the_normal_checks():
    move = clean_move(vehicle_id=None)
    result = check_message("new_request", [move], RECEIVED_AT)
    assert result == [["missing_vehicle_id"]]


def test_one_message_can_create_one_order_and_review_one_move():
    complete = clean_move()
    incomplete = clean_move(vehicle_id=None)
    result = check_message("new_request", [complete, incomplete], RECEIVED_AT)
    assert result == [[], ["missing_vehicle_id"]]
