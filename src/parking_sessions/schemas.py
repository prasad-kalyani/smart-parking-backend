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
    exitTime: datetime | None = None
    updatedAt: datetime