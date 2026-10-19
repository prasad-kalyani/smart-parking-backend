from datetime import datetime, timezone

from src.config import get_db

COLLECTION = "parkingSlots"


def _slots():
    return get_db().collection(COLLECTION)


def build_slot_document(slot_id: str, label: str, is_enabled: bool) -> dict:
    """The structure of one document in the parkingSlots collection."""
    now = datetime.now(timezone.utc)  # server-generated timestamp
    return {
        "slotId": slot_id,
        "label": label,
        "isEnabled": is_enabled,
        "isOccupied": False,  # physical state, changed only by hardware later
        "createdAt": now,
        "updatedAt": now,
    }


def create_slot(slot_id: str, data: dict) -> None:
    # .create() fails with AlreadyExists if the document exists,
    # so two simultaneous requests can't both create the same slot.
    _slots().document(slot_id).create(data)


def get_slot(slot_id: str) -> dict | None:
    snapshot = _slots().document(slot_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def list_slots() -> list[dict]:
    slots = [snapshot.to_dict() for snapshot in _slots().stream()]
    return sorted(slots, key=lambda s: s["slotId"])


def update_slot(slot_id: str, changes: dict) -> None:
    changes["updatedAt"] = datetime.now(timezone.utc)
    _slots().document(slot_id).update(changes)