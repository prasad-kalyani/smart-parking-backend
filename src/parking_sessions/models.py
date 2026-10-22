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
        "entryGateCommandSentAt": None,  # set when the MQTT open command is sent at entry
        "exitTime": None,  # set when the session is completed (paid)
        "paymentId": None,  # set when the session is completed (paid)
        "gateCommandSentAt": None,  # set when the MQTT open command is sent at EXIT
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
    """A PAID session completed since `completed_since` whose exit gate command was never sent."""
    query = _sessions().where(filter=FieldFilter("vehicleNumber", "==", vehicle_number)).where(
        filter=FieldFilter("status", "==", "completed")
    )
    waiting = [
        session
        for session in (snapshot.to_dict() for snapshot in query.stream())
        if session.get("paymentId") is not None  # only sessions completed by a payment
        and session.get("gateCommandSentAt") is None
        and session.get("exitTime") is not None
        and session["exitTime"] >= completed_since
    ]
    return max(waiting, key=lambda s: s["exitTime"]) if waiting else None


def mark_entry_gate_command_sent(session_id: str) -> None:
    now = datetime.now(timezone.utc)  # server-generated timestamp
    _sessions().document(session_id).update({"entryGateCommandSentAt": now, "updatedAt": now})


def mark_gate_command_sent(session_id: str) -> None:
    """Record that the EXIT gate command was sent."""
    now = datetime.now(timezone.utc)  # server-generated timestamp
    _sessions().document(session_id).update({"gateCommandSentAt": now, "updatedAt": now})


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