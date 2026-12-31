"""Pydantic models for the extracted message. No business-rule logic here, that lives in checks.py.

The move_date validator below is the one exception: it only checks that the
string is a real ISO date, so a malformed date is treated as a format problem
(retried once) instead of crashing checks.py later.
"""

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, field_validator


class Move(BaseModel):
    vehicle_id: Optional[str] = None
    pickup: Optional[str] = None
    delivery: Optional[str] = None
    move_date: Optional[str] = None
    date_text: Optional[str] = None
    contact: Optional[str] = None

    @field_validator("move_date")
    @classmethod
    def move_date_must_be_iso(cls, value):
        if value is None:
            return value
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"move_date must be an ISO date (YYYY-MM-DD), got {value!r}")
        return value


class ExtractedMessage(BaseModel):
    intent: Literal["new_request", "change_request", "other"]
    summary_en: str
    moves: list[Move] = []
