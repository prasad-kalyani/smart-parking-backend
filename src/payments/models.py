import secrets
from datetime import datetime, timedelta, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from src.config import get_db, settings
from src.parking_sessions.models import COLLECTION as SESSIONS_COLLECTION

COLLECTION = "payments"  # each document is one bill: "pending" until it is paid
ATTEMPTS_COLLECTION = "paymentCodeAttempts"  # wrong-code counter, one document per user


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


def _attempts():
    return get_db().collection(ATTEMPTS_COLLECTION)


def generate_unique_code() -> str:
    """A random 6-digit code that no pending bill is currently using."""
    for _ in range(10):
        code = f"{secrets.randbelow(1_000_000):06d}"  # e.g. "048213"
        query = _payments().where(filter=FieldFilter("paymentCode", "==", code)).where(
            filter=FieldFilter("status", "==", "pending")
        )
        if not list(query.stream()):
            return code
    raise RuntimeError("Could not generate a unique payment code")


def build_payment_document(session: dict, duration_seconds: int, amount_due: int, payment_code: str) -> dict:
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
        "paymentCode": payment_code,
        "codeExpiresAt": now + timedelta(minutes=settings.payment_code_minutes),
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


def find_pending_by_code(code: str, now: datetime) -> dict | None:
    """The unpaid, unexpired bill that uses this code, or None."""
    query = _payments().where(filter=FieldFilter("paymentCode", "==", code)).where(
        filter=FieldFilter("status", "==", "pending")
    )
    for snapshot in query.stream():
        bill = snapshot.to_dict()
        if bill.get("codeExpiresAt") is not None and bill["codeExpiresAt"] > now:
            return bill
    return None


def list_pending_bills(now: datetime) -> list[dict]:
    """All unpaid bills whose code has not expired, newest first."""
    query = _payments().where(filter=FieldFilter("status", "==", "pending"))
    bills = [
        bill
        for bill in (snapshot.to_dict() for snapshot in query.stream())
        if bill.get("codeExpiresAt") is not None and bill["codeExpiresAt"] > now
    ]
    return sorted(bills, key=lambda b: b["updatedAt"], reverse=True)


def upsert_pending_bill(data: dict) -> dict:
    """Create the session's pending bill, or refresh it if one already exists.

    A refreshed bill keeps its code but gets a new expiry time.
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
                "paymentCode": bill.get("paymentCode") or data["paymentCode"],
                "codeExpiresAt": data["codeExpiresAt"],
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


# ---------------------------------------------------------------------------
# Wrong-code counter (protects the 6-digit codes from guessing)
# ---------------------------------------------------------------------------

def is_locked_out(user_id: str, now: datetime, max_attempts: int, window: timedelta) -> bool:
    snapshot = _attempts().document(user_id).get()
    if not snapshot.exists:
        return False
    record = snapshot.to_dict()
    return record["failedCount"] >= max_attempts and record["windowStart"] > now - window


def record_failed_attempt(user_id: str, now: datetime, window: timedelta) -> None:
    ref = _attempts().document(user_id)
    snapshot = ref.get()
    if not snapshot.exists:
        ref.create({"failedCount": 1, "windowStart": now})
        return
    record = snapshot.to_dict()
    if record["windowStart"] > now - window:
        ref.update({"failedCount": record["failedCount"] + 1})
    else:  # the old window is over: start counting again
        ref.update({"failedCount": 1, "windowStart": now})


def clear_failed_attempts(user_id: str) -> None:
    ref = _attempts().document(user_id)
    if ref.get().exists:
        ref.update({"failedCount": 0})

def list_paid_since(since: datetime) -> list[dict]:
    """Bills that were paid at or after `since`."""
    # Unpaid bills have paidAt = None, which a range filter never matches.
    query = _payments().where(filter=FieldFilter("paidAt", ">=", since))
    return [
        payment
        for payment in (snapshot.to_dict() for snapshot in query.stream())
        if payment["status"] == "paid"
    ]


def list_payments(user_id: str | None = None, is_admin: bool = False, limit: int = 50) -> list[dict]:
    """List paid payments. Admins see all; normal users see only their own."""
    query = _payments()
    if not is_admin:
        if not user_id:
            return []
        query = query.where(filter=FieldFilter("paidBy", "==", user_id))
    payments = [
        payment
        for payment in (snapshot.to_dict() for snapshot in query.stream())
        if payment.get("status") == "paid"
    ]
    # Sort descending by paidAt or createdAt
    payments.sort(
        key=lambda p: p.get("paidAt") or p.get("createdAt") or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return payments[:limit]
