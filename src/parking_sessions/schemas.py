from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

# Shared with the recognition feature so both agree on what a valid plate looks like.
VEHICLE_NUMBER_PATTERN = r"^[A-Z0-9]{4,12}$"


def normalize_vehicle_number(value: str) -> str:
    """'mh 12-ab 1234' -> 'MH12AB1234'."""
    return value.strip().upper().replace(" ", "").replace("-", "")


class SessionCreate(BaseModel):
    vehicleNumber: str = Field(pattern=VEHICLE_NUMBER_PATTERN, examples=["MH12AB1234"])
    slotId: str = Field(pattern=r"^[A-Z0-9_-]{1,10}$", examples=["S1"])

    @field_validator("vehicleNumber", mode="before")
    @classmethod
    def clean_vehicle_number(cls, value: Any) -> Any:
        # Runs before the pattern check.
        if isinstance(value, str):
            return normalize_vehicle_number(value)
        return value


class SessionResponse(BaseModel):
    sessionId: str
    vehicleNumber: str
    slotId: str
    status: str  # "active" or "completed"
    entryTime: datetime
    exitTime: datetime | None = None  # when the session was completed (paid)
    exitGateOpenedAt: datetime | None = None  # when the physical exit gate was opened
    updatedAt: datetime


class EntryResponse(BaseModel):
    """Decision for a vehicle at the entry gate. Open the gate ONLY if openGate is true."""

    openGate: bool
    # entry_allowed | plate_not_recognized | vehicle_already_inside
    # | no_slot_available | slot_conflict
    reason: str
    message: str
    eventId: str  # the recognitionEvents record for this photo
    plate: str | None = None
    slotId: str | None = None
    sessionId: str | None = None
    entryTime: datetime | None = None


class ExitResponse(BaseModel):
    """Result of an exit attempt. Open the gate ONLY if openGate is true."""

    openGate: bool
    # exit_allowed | payment_required | plate_not_recognized | no_active_session
    reason: str
    message: str
    eventId: str
    plate: str | None = None
    sessionId: str | None = None
    slotId: str | None = None
    entryTime: datetime | None = None
    exitTime: datetime | None = None  # set when the session was completed
    durationSeconds: int | None = None
    durationMinutes: int | None = None
    # Filled in when payment_required:
    paymentId: str | None = None
    amountDue: int | None = None
    currency: str | None = None