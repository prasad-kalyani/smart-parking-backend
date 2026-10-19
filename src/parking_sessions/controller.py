from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, UploadFile

from src.parking_sessions import models
from src.parking_sessions.schemas import SessionCreate
from src.recognition import controller as recognition_controller  # reuse Feature 5
from src.reservations import models as reservation_models  # reuse Feature 3
from src.slots import models as slot_models  # reuse Feature 2

# A walk-in cannot take a slot that someone has reserved starting within this time.
RESERVATION_BUFFER = timedelta(minutes=30)


def create_session(payload: SessionCreate) -> dict:
    slot = slot_models.get_slot(payload.slotId)
    if slot is None:
        raise HTTPException(status_code=404, detail=f"Slot {payload.slotId} not found")
    if not slot["isEnabled"]:
        raise HTTPException(status_code=400, detail=f"Slot {payload.slotId} is not enabled")

    data = models.build_session_document(payload.vehicleNumber, payload.slotId)
    try:
        models.create_session_atomic(data)
    except models.SessionConflict as error:
        raise HTTPException(status_code=409, detail=str(error))
    return data


def list_sessions(status: str | None) -> list[dict]:
    return models.list_sessions(status)


def get_session(session_id: str) -> dict:
    session = models.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


# ---------------------------------------------------------------------------
# Entry and exit
# ---------------------------------------------------------------------------

def calculate_duration_seconds(entry_time: datetime, now: datetime) -> int:
    return max(0, int((now - entry_time).total_seconds()))


def _slot_is_reserved_soon(slot_id: str, now: datetime) -> bool:
    """True if an active reservation covers this slot now or within the buffer."""
    for reservation in reservation_models.list_active_for_slot(slot_id):
        if reservation["startTime"] <= now + RESERVATION_BUFFER and reservation["endTime"] > now:
            return True
    return False


def _choose_slot(now: datetime) -> str | None:
    """Pick the first slot (S1, S2, ...) that can safely take a new vehicle."""
    slots_in_use = {s["slotId"] for s in models.list_sessions("active")}
    for slot in slot_models.list_slots():  # already sorted by slotId
        if not slot["isEnabled"]:
            continue
        if slot["isOccupied"]:  # physical sensor state, set by hardware
            continue
        if slot["slotId"] in slots_in_use:
            continue
        if _slot_is_reserved_soon(slot["slotId"], now):
            continue
        return slot["slotId"]
    return None


def _entry_result(event: dict, open_gate: bool, reason: str, message: str, session: dict | None = None) -> dict:
    return {
        "openGate": open_gate,
        "reason": reason,
        "message": message,
        "eventId": event["eventId"],
        # Only a "recognized" plate is trusted, so never echo an unreliable one.
        "plate": event["plate"] if event["status"] == "recognized" else None,
        "slotId": session["slotId"] if session else None,
        "sessionId": session["sessionId"] if session else None,
        "entryTime": session["entryTime"] if session else None,
    }


def process_entry(upload: UploadFile) -> dict:
    # Step 1: recognize the plate (may raise 400/413/502 for bad image or provider outage).
    event = recognition_controller.recognize_plate(upload)
    if event["status"] != "recognized":
        return _entry_result(
            event, False, "plate_not_recognized",
            "Plate not clearly recognized. Please reposition the vehicle and try again.",
        )
    plate = event["plate"]

    # Step 2: the vehicle must not already be parked.
    if models.get_active_session_for_vehicle(plate) is not None:
        return _entry_result(event, False, "vehicle_already_inside",
                             "This vehicle already has an active parking session.")

    # Step 3: find a free slot.
    slot_id = _choose_slot(datetime.now(timezone.utc))
    if slot_id is None:
        return _entry_result(event, False, "no_slot_available", "No parking slot is available right now.")

    # Step 4: create the session (atomic check inside). Only now may the gate open.
    session = models.build_session_document(plate, slot_id)
    try:
        models.create_session_atomic(session)
    except models.SessionConflict:
        return _entry_result(event, False, "slot_conflict",
                             "The slot was taken at the same moment. Please try again.")

    return _entry_result(event, True, "entry_allowed", f"Entry allowed. Please park in slot {slot_id}.", session)


def _exit_result(
    event: dict,
    reason: str,
    message: str,
    session: dict | None = None,
    duration_seconds: int | None = None,
) -> dict:
    return {
        # Payments (Feature 7) will decide when this can become True.
        "openGate": False,
        "reason": reason,
        "message": message,
        "eventId": event["eventId"],
        "plate": event["plate"] if event["status"] == "recognized" else None,
        "sessionId": session["sessionId"] if session else None,
        "slotId": session["slotId"] if session else None,
        "entryTime": session["entryTime"] if session else None,
        "durationSeconds": duration_seconds,
        "durationMinutes": duration_seconds // 60 if duration_seconds is not None else None,
    }


def process_exit(upload: UploadFile) -> dict:
    event = recognition_controller.recognize_plate(upload)
    if event["status"] != "recognized":
        return _exit_result(
            event, "plate_not_recognized",
            "Plate not clearly recognized. Please reposition the vehicle and try again.",
        )

    session = models.get_active_session_for_vehicle(event["plate"])
    if session is None:
        return _exit_result(event, "no_active_session", "No active parking session found for this vehicle.")

    duration_seconds = calculate_duration_seconds(session["entryTime"], datetime.now(timezone.utc))
    # Read-only for now: the session is NOT completed and the gate stays closed
    # until the payment feature exists.
    return _exit_result(event, "payment_required", "Payment is required before exit.", session, duration_seconds)