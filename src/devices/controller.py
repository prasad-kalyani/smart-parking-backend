from src.config import settings
from src.devices.schemas import SlotReadingsRequest
from src.slots import models as slot_models  # reuse the slot code from Feature 2


def process_slot_readings(payload: SlotReadingsRequest) -> dict:
    """Turn distance readings into slot occupancy. The backend applies the rule."""
    slots = {slot["slotId"]: slot for slot in slot_models.list_slots()}
    results = []

    for reading in payload.readings:
        slot = slots.get(reading.slotId)

        if slot is None:
            results.append({"slotId": reading.slotId, "outcome": "unknown_slot", "isOccupied": None})
            continue

        if reading.distanceCm is None:
            # No echo: we cannot tell, so keep whatever state we had.
            results.append({"slotId": reading.slotId, "outcome": "no_echo", "isOccupied": slot["isOccupied"]})
            continue

        occupied = reading.distanceCm < settings.slot_occupied_distance_cm
        if occupied == slot["isOccupied"]:
            outcome = "unchanged"  # nothing is written, which saves Firestore writes
        else:
            slot_models.update_slot(reading.slotId, {"isOccupied": occupied})
            outcome = "changed"
        results.append({"slotId": reading.slotId, "outcome": outcome, "isOccupied": occupied})

    return {"results": results}