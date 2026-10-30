from datetime import datetime

from pydantic import BaseModel, Field


class SlotCreate(BaseModel):
    slotId: str = Field(pattern=r"^[A-Z0-9_-]{1,10}$", examples=["S1"])
    label: str = Field(min_length=1, max_length=50, examples=["Slot S1"])
    isEnabled: bool = True


class SlotUpdate(BaseModel):
    """Only basic slot info can be changed here. Occupancy is updated via /occupancy endpoint or hardware."""

    label: str | None = Field(default=None, min_length=1, max_length=50)
    isEnabled: bool | None = None


class SlotOccupancyUpdate(BaseModel):
    isOccupied: bool


class SlotResponse(BaseModel):
    slotId: str
    label: str
    isEnabled: bool
    isOccupied: bool
    isAvailable: bool
    createdAt: datetime
    updatedAt: datetime


class SeedResponse(BaseModel):
    created: list[str]
    alreadyExisted: list[str]