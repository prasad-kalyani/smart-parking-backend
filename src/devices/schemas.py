from pydantic import BaseModel, Field, model_validator


class SlotReading(BaseModel):
    slotId: str = Field(pattern=r"^[A-Z0-9_-]{1,10}$", examples=["S1"])
    # Distance from the sensor to the nearest object. null = the sensor got no echo.
    distanceCm: float | None = Field(default=None, ge=0, le=500, examples=[8.4])
    # Direct occupancy flag from ultrasonic sensor threshold evaluation
    isOccupied: bool | None = Field(default=None, examples=[True])


class SlotReadingsRequest(BaseModel):
    readings: list[SlotReading] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def slot_ids_must_be_unique(self):
        ids = [reading.slotId for reading in self.readings]
        if len(ids) != len(set(ids)):
            raise ValueError("each slot may appear only once per request")
        return self


class SlotReadingResult(BaseModel):
    slotId: str
    outcome: str  # changed | unchanged | no_echo | unknown_slot
    isOccupied: bool | None = None  # the slot's current state (null for an unknown slot)


class SlotReadingsResponse(BaseModel):
    results: list[SlotReadingResult]