from datetime import datetime, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from src.config import get_db

COLLECTION = "parkingSessions"


class SessionConflict(Exception):
    """Raised when the vehicle or the slot already has an active session."""


def _sessions():
    return get_db().collection(COLLECTION)


def _active_where(field: str, value: str):
    """Query: sessions where <field> == value and status == 'active'."""
    return _sessions().where(filter=FieldFilter(field, "==", value)).where(
        filter=FieldFilter("status", "==", "active")
    )


def build_session_document(vehicle_number: str, slot_id: str) -> dict:
    """The structure of one document in the parkingSessions collection."""
    now = datetime.now(timezone.utc)  # server-generated timestamp
    return {
        "vehicleNumber": vehicle_number,
        "slotId": slot_id,
        "status": "active",
        "entryTime": now,
        "exitTime": None,  # set when the session is completed (paid)
        "exitGateOpenedAt": None,  # set when the physical exit gate is opened
        "updatedAt": now,
    }


def create_session_atomic(data: dict) -> dict:
    """Save the session only if the vehicle and the slot have no active session.

    Both checks and the save happen in ONE Firestore transaction, so two
    simultaneous requests cannot both create a conflicting session.
    """
    db = get_db()
    ref = _sessions().document()  # Firestore creates a unique ID
    data["sessionId"] = ref.id
    transaction = db.transaction()

    @firestore.transactional
    def run(transaction):
        if list(_active_where("vehicleNumber", data["vehicleNumber"]).stream(transaction=transaction)):
            raise SessionConflict(f"Vehicle {data['vehicleNumber']} already has an active session")
        if list(_active_where("slotId", data["slotId"]).stream(transaction=transaction)):
            raise SessionConflict(f"Slot {data['slotId']} already has an active session")
        transaction.create(ref, data)

    run(transaction)
    return data


def get_session(session_id: str) -> dict | None:
    snapshot = _sessions().document(session_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def get_active_session_for_vehicle(vehicle_number: str) -> dict | None:
    """The vehicle's active session, or None if it is not parked."""
    snapshots = list(_active_where("vehicleNumber", vehicle_number).stream())
    return snapshots[0].to_dict() if snapshots else None


def find_session_awaiting_exit(vehicle_number: str, completed_since: datetime) -> dict | None:
    """A session completed (paid) since `completed_since` whose exit gate has not opened yet."""
    query = _sessions().where(filter=FieldFilter("vehicleNumber", "==", vehicle_number)).where(
        filter=FieldFilter("status", "==", "completed")
    )
    waiting = [
        session
        for session in (snapshot.to_dict() for snapshot in query.stream())
        if session.get("exitGateOpenedAt") is None
        and session.get("exitTime") is not None
        and session["exitTime"] >= completed_since
    ]
    return max(waiting, key=lambda s: s["exitTime"]) if waiting else None


def mark_exit_gate_opened(session_id: str) -> bool:
    """Record that the exit gate opened for this session. True only the FIRST time.

    A transaction makes sure two simultaneous requests cannot both succeed,
    so one payment can open the gate only once.
    """
    db = get_db()
    ref = _sessions().document(session_id)
    transaction = db.transaction()

    @firestore.transactional
    def run(transaction):
        session = ref.get(transaction=transaction).to_dict()
        if session is None or session.get("exitGateOpenedAt") is not None:
            return False
        now = datetime.now(timezone.utc)
        transaction.update(ref, {"exitGateOpenedAt": now, "updatedAt": now})
        return True

    return run(transaction)


def list_sessions(status: str | None = None) -> list[dict]:
    if status is None:
        snapshots = _sessions().stream()
    else:
        snapshots = _sessions().where(filter=FieldFilter("status", "==", status)).stream()
    sessions = [snapshot.to_dict() for snapshot in snapshots]
    # Newest first. Sorted in Python so Firestore doesn't need a custom index.
    return sorted(sessions, key=lambda s: s["entryTime"], reverse=True)


def complete_session(session_id: str) -> None:
    """Mark a session completed without any payment checks.

    The app never calls this: paying a bill completes the session inside the
    payment transaction. It is kept as a simple helper for tests.
    """
    now = datetime.now(timezone.utc)
    _sessions().document(session_id).update(
        {"status": "completed", "exitTime": now, "updatedAt": now}
    )