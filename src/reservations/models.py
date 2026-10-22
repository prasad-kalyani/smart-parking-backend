from datetime import datetime, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from src.config import get_db

COLLECTION = "reservations"


class ReservationConflict(Exception):
    """Raised when the slot is already reserved for an overlapping time."""


def _reservations():
    return get_db().collection(COLLECTION)


def build_reservation_document(user_id: str, slot_id: str, start: datetime, end: datetime) -> dict:
    """The structure of one document in the reservations collection."""
    now = datetime.now(timezone.utc)  # server-generated timestamp
    return {
        "userId": user_id,
        "slotId": slot_id,
        "startTime": start,
        "endTime": end,
        "status": "active",
        "createdAt": now,
        "updatedAt": now,
        "cancelledAt": None,
    }


def create_reservation_atomic(data: dict) -> dict:
    """Save the reservation only if no active reservation overlaps it.

    The overlap check and the save happen inside ONE Firestore transaction.
    If another request changes the same data while we are checking, Firestore
    retries the whole function, so two users cannot both book the same time.
    """
    db = get_db()
    ref = _reservations().document()  # Firestore creates a unique ID
    data["reservationId"] = ref.id
    transaction = db.transaction()

    @firestore.transactional
    def run(transaction):
        # Equality-only filters need no custom Firestore index.
        query = _reservations().where(
            filter=FieldFilter("slotId", "==", data["slotId"])
        ).where(filter=FieldFilter("status", "==", "active"))

        for snapshot in query.stream(transaction=transaction):
            other = snapshot.to_dict()
            # Two time ranges overlap if each starts before the other ends.
            if other["startTime"] < data["endTime"] and other["endTime"] > data["startTime"]:
                raise ReservationConflict()

        transaction.create(ref, data)

    run(transaction)
    return data


def get_reservation(reservation_id: str) -> dict | None:
    snapshot = _reservations().document(reservation_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def list_reservations_for_user(user_id: str) -> list[dict]:
    query = _reservations().where(filter=FieldFilter("userId", "==", user_id))
    reservations = [snapshot.to_dict() for snapshot in query.stream()]
    # Sorted in Python so Firestore doesn't need a custom index.
    return sorted(reservations, key=lambda r: r["startTime"])


def list_active_for_slot(slot_id: str) -> list[dict]:
    """All active (not cancelled) reservations for one slot. Used by vehicle entry."""
    query = _reservations().where(
        filter=FieldFilter("slotId", "==", slot_id)
    ).where(filter=FieldFilter("status", "==", "active"))
    return [snapshot.to_dict() for snapshot in query.stream()]


def cancel_reservation(reservation_id: str) -> None:
    now = datetime.now(timezone.utc)
    _reservations().document(reservation_id).update(
        {"status": "cancelled", "cancelledAt": now, "updatedAt": now}
    )

def list_not_ended(now: datetime) -> list[dict]:
    """Reservations that have not ended yet and are not cancelled."""
    # A range filter on one field needs no custom Firestore index.
    query = _reservations().where(filter=FieldFilter("endTime", ">", now))
    return [
        reservation
        for reservation in (snapshot.to_dict() for snapshot in query.stream())
        if reservation["status"] == "active"
    ]