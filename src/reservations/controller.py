from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from src.reservations import models
from src.reservations.schemas import ReservationCreate
from src.slots import models as slot_models  # reuse the slot code from Feature 2

MAX_DURATION = timedelta(hours=24)
START_GRACE = timedelta(minutes=1)


def create_reservation(user_id: str, payload: ReservationCreate) -> dict:
    slot = slot_models.get_slot(payload.slotId)
    if slot is None:
        raise HTTPException(status_code=404, detail=f"Slot {payload.slotId} not found")
    if not slot["isEnabled"]:
        raise HTTPException(status_code=400, detail=f"Slot {payload.slotId} is not available for reservations")

    now = datetime.now(timezone.utc)
    if payload.startTime < now - START_GRACE:
        raise HTTPException(status_code=400, detail="startTime cannot be in the past")
    if payload.endTime - payload.startTime > MAX_DURATION:
        raise HTTPException(status_code=400, detail="A reservation cannot be longer than 24 hours")

    data = models.build_reservation_document(user_id, payload.slotId, payload.startTime, payload.endTime)
    try:
        models.create_reservation_atomic(data)
    except models.ReservationConflict:
        raise HTTPException(status_code=409, detail="This slot is already reserved for an overlapping time")
    return data


def list_my_reservations(user_id: str) -> list[dict]:
    return models.list_reservations_for_user(user_id)


def get_my_reservation(user_id: str, reservation_id: str) -> dict:
    reservation = models.get_reservation(reservation_id)
    # Someone else's reservation gets the same 404 as a missing one,
    # so users cannot discover other people's reservation IDs.
    if reservation is None or reservation["userId"] != user_id:
        raise HTTPException(status_code=404, detail="Reservation not found")
    return reservation


def cancel_my_reservation(user_id: str, reservation_id: str) -> dict:
    reservation = get_my_reservation(user_id, reservation_id)
    if reservation["status"] == "cancelled":
        raise HTTPException(status_code=409, detail="Reservation is already cancelled")
    models.cancel_reservation(reservation_id)
    return get_my_reservation(user_id, reservation_id)