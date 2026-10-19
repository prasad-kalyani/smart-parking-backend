from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator, model_validator


class ReservationCreate(BaseModel):
    slotId: str = Field(pattern=r"^[A-Z0-9_-]{1,10}$", examples=["S1"])
    startTime: datetime = Field(examples=["2026-10-25T10:00:00+05:30"])
    endTime: datetime = Field(examples=["2026-10-25T12:00:00+05:30"])

    @field_validator("startTime", "endTime")
    @classmethod
    def must_include_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("must include a timezone, for example 2026-10-25T10:00:00Z")
        return value.astimezone(timezone.utc)  # store everything in UTC

    @model_validator(mode="after")
    def end_must_be_after_start(self):
        if self.endTime <= self.startTime:
            raise ValueError("endTime must be after startTime")
        return self


class ReservationResponse(BaseModel):
    reservationId: str
    userId: str
    slotId: str
    startTime: datetime
    endTime: datetime
    status: str  # "active" or "cancelled"
    createdAt: datetime
    updatedAt: datetime
    cancelledAt: datetime | None = None