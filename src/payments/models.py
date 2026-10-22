from datetime import datetime, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from src.config import get_db, settings

COLLECTION = "payments"  # each document is one bill: "pending" until it is paid


class PaymentNotFound(Exception):
    """No payment document with that ID."""


class AmountMismatch(Exception):
    """The amount sent by the client does not match the server's bill."""

    def __init__(self, expected: int):
        self.expected = expected


def _payments():
    return get_db().collection(COLLECTION)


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


def list_for_session(session_id: str) -> list[dict]:
    query = _payments().where(filter=FieldFilter("sessionId", "==", session_id))
    return [snapshot.to_dict() for snapshot in query.stream()]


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


def pay_atomic(payment_id: str, amount: int, user_id: str) -> tuple[dict, bool]:
    """Mark a bill as paid, exactly once.

    Returns (payment, newly_paid). Reading the bill, checking the amount and
    marking it paid all happen in ONE transaction, so repeated or simultaneous
    requests can never record two successful payments for the same bill.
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

        now = datetime.now(timezone.utc)  # server-generated timestamp
        changes = {
            "status": "paid",
            "method": "mock",
            "paidBy": user_id,
            "paidAt": now,
            "updatedAt": now,
        }
        transaction.update(ref, changes)
        return {**payment, **changes}, True

    return run(transaction)