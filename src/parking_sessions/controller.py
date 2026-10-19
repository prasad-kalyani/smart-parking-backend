from fastapi import HTTPException

from src.parking_sessions import models
from src.parking_sessions.schemas import SessionCreate
from src.slots import models as slot_models  # reuse the slot code from Feature 2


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