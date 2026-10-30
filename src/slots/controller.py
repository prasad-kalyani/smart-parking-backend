from fastapi import HTTPException
from google.api_core.exceptions import AlreadyExists

from src.slots import models
from src.slots.schemas import SlotCreate, SlotUpdate

DEMO_SLOTS = ["S1", "S2", "S3", "S4"]


def _to_response(slot: dict) -> dict:
    """Add the computed isAvailable field."""
    slot["isAvailable"] = slot["isEnabled"] and not slot["isOccupied"]
    return slot


def create_slot(payload: SlotCreate) -> dict:
    data = models.build_slot_document(payload.slotId, payload.label, payload.isEnabled)
    try:
        models.create_slot(payload.slotId, data)
    except AlreadyExists:
        raise HTTPException(status_code=409, detail=f"Slot {payload.slotId} already exists")
    return _to_response(data)


def list_slots() -> list[dict]:
    return [_to_response(slot) for slot in models.list_slots()]


def get_slot(slot_id: str) -> dict:
    slot = models.get_slot(slot_id.upper())
    if slot is None:
        raise HTTPException(status_code=404, detail=f"Slot {slot_id} not found")
    return _to_response(slot)


def update_slot(slot_id: str, payload: SlotUpdate) -> dict:
    slot_id = slot_id.upper()
    changes = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not changes:
        raise HTTPException(status_code=400, detail="Provide at least one field to update")
    if models.get_slot(slot_id) is None:
        raise HTTPException(status_code=404, detail=f"Slot {slot_id} not found")
    models.update_slot(slot_id, changes)
    return get_slot(slot_id)


def update_slot_occupancy(slot_id: str, is_occupied: bool) -> dict:
    slot_id = slot_id.upper()
    if models.get_slot(slot_id) is None:
        raise HTTPException(status_code=404, detail=f"Slot {slot_id} not found")
    models.update_slot(slot_id, {"isOccupied": is_occupied})
    return get_slot(slot_id)


def seed_demo_slots() -> dict:
    """Create S1-S4 if they don't exist yet. Safe to call repeatedly."""
    created, already_existed = [], []
    for slot_id in DEMO_SLOTS:
        data = models.build_slot_document(slot_id, f"Slot {slot_id}", True)
        try:
            models.create_slot(slot_id, data)
            created.append(slot_id)
        except AlreadyExists:
            already_existed.append(slot_id)
    return {"created": created, "alreadyExisted": already_existed}