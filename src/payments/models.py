from datetime import datetime, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from src.config import get_db, settings
from src.parking_sessions.models import COLLECTION as SESSIONS_COLLECTION

COLLECTION = "payments"  # each document is one bill: "pending" until it is paid


class PaymentNotFound(Exception):
    """No payment document with that ID."""


class AmountMismatch(Exception):
    """The amount sent by the client does not match the server's bill."""

    def __init__(self, expected: int):
        self.expected = expected


class SessionNotActive(Exception):
    """The parking session this bill belongs to is missing or already completed."""


class BillOutOfDate(Exception):
    """Parking time has grown since the bill was made, so the bill no longer covers the stay."""


def _payments():
    return get_db().collection(COLLECTION)


def _sessions():
    return get_db().collection(SESSIONS_COLLECTION)


def build_payment_document(session: dict, duration_seconds: int, amount_due: int) -> dict:
    """The structure of one document in the payments collection."""
    now = datetime.now(timezone.utc)  # server-generated timestamp
    return {
        "sessionId": session["sessionId"],
        "vehicleNumber": session["vehicleNumber"],
        "slotId": session["slotId"],
        "amount": amount_due,
        "currency": settings.parking_currency,
        "hourlyRate": settings.parking_hourly_rate,
        "durationSeconds": duration_seconds,
        "status": "pending",
        "method": None,
        "paidBy": None,
        "paidAt": None,
        "createdAt": now,
        "updatedAt": now,
    }


def get_payment(payment_id: str) -> dict | None:
    snapshot = _payments().document(payment_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def upsert_pending_bill(data: dict) -> dict:
    """Create the session's pending bill, or refresh it if one already exists.

    Runs in a transaction so two simultaneous exit attempts cannot
    create two pending bills for the same session.
    """
    db = get_db()
    new_ref = _payments().document()  # Firestore creates a unique ID
    transaction = db.transaction()

    @firestore.transactional
    def run(transaction):
        query = _payments().where(filter=FieldFilter("sessionId", "==", data["sessionId"])).where(
            filter=FieldFilter("status", "==", "pending")
        )
        existing = list(query.stream(transaction=transaction))
        if existing:
            bill = existing[0].to_dict()
            changes = {
                "amount": data["amount"],
                "durationSeconds": data["durationSeconds"],
                "hourlyRate": data["hourlyRate"],
                "currency": data["currency"],
                "updatedAt": data["updatedAt"],
            }
            transaction.update(_payments().document(bill["paymentId"]), changes)
            return {**bill, **changes}

        data["paymentId"] = new_ref.id
        transaction.create(new_ref, data)
        return data

    return run(transaction)


def pay_and_complete_session_atomic(payment_id: str, amount: int, user_id: str, fee_for_stay) -> tuple[dict, bool]:
    """Mark a bill paid AND complete its parking session, all or nothing.

    Returns (payment, newly_paid). Everything happens in ONE transaction:
      1. read the bill (a repeated request for a paid bill changes nothing),
      2. verify the client's amount against the stored bill,
      3. read the session and check the bill still covers the stay,
      4. mark the bill paid and the session completed.
    `fee_for_stay(entry_time, now)` is the pricing function, passed in by the controller.
    The MQTT gate command is sent AFTER this transaction has committed.
    """
    db = get_db()
    ref = _payments().document(payment_id)
    transaction = db.transaction()

    @firestore.transactional
    def run(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            raise PaymentNotFound()
        payment = snapshot.to_dict()

        if payment["status"] == "paid":
            return payment, False  # repeated request: nothing new is recorded

        # Verify against OUR stored amount, never trust the client's number.
        if amount != payment["amount"]:
            raise AmountMismatch(payment["amount"])

        session_ref = _sessions().document(payment["sessionId"])
        session_snapshot = session_ref.get(transaction=transaction)
        session = session_snapshot.to_dict() if session_snapshot.exists else None
        if session is None or session["status"] != "active":
            raise SessionNotActive()

        now = datetime.now(timezone.utc)  # server-generated timestamp
        if payment["amount"] < fee_for_stay(session["entryTime"], now):
            raise BillOutOfDate()

        payment_changes = {
            "status": "paid",
            "method": "mock",
            "paidBy": user_id,
            "paidAt": now,
            "updatedAt": now,
        }
        transaction.update(ref, payment_changes)
        transaction.update(
            session_ref,
            {"status": "completed", "exitTime": now, "paymentId": payment_id, "updatedAt": now},
        )
        return {**payment, **payment_changes}, True

    return run(transaction)