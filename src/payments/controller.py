from datetime import datetime, timedelta, timezone
from math import ceil

from fastapi import HTTPException

from src import mqtt_client
from src.config import settings
from src.parking_sessions import models as session_models
from src.payments import models
from src.payments.schemas import MockPaymentRequest

# After paying, the exit gate command may still be (re)sent for this long.
GATE_COMMAND_WINDOW = timedelta(minutes=15)
# Wrong 6-digit codes allowed per user, and how long the lockout lasts.
MAX_FAILED_CODE_ATTEMPTS = 5
CODE_LOCKOUT = timedelta(minutes=10)


def calculate_duration_seconds(entry_time: datetime, now: datetime) -> int:
    return max(0, int((now - entry_time).total_seconds()))


def calculate_fee(duration_seconds: int) -> int:
    """Charge per started hour, minimum one hour. The rate comes from settings."""
    hours = max(1, ceil(duration_seconds / 3600))
    return hours * settings.parking_hourly_rate


def fee_for_stay(entry_time: datetime, now: datetime) -> int:
    return calculate_fee(calculate_duration_seconds(entry_time, now))


def request_payment(session: dict, duration_seconds: int, amount_due: int) -> dict:
    """Create (or refresh) the session's pending bill and its 6-digit code."""
    data = models.build_payment_document(session, duration_seconds, amount_due, models.generate_unique_code())
    return models.upsert_pending_bill(data)


def get_payment(payment_id: str) -> dict:
    payment = models.get_payment(payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


def lookup_by_code(code: str, user_id: str) -> dict:
    """Find the unpaid bill for a 6-digit code. Wrong codes are counted per user."""
    now = datetime.now(timezone.utc)
    if models.is_locked_out(user_id, now, MAX_FAILED_CODE_ATTEMPTS, CODE_LOCKOUT):
        raise HTTPException(status_code=429, detail="Too many wrong codes. Please try again in a few minutes.")

    payment = models.find_pending_by_code(code, now)
    if payment is None:
        models.record_failed_attempt(user_id, now, CODE_LOCKOUT)
        # Same message for "wrong" and "expired" so nothing is revealed.
        raise HTTPException(status_code=404, detail="Invalid or expired code")

    models.clear_failed_attempts(user_id)
    return payment


def list_pending_bills() -> list[dict]:
    return models.list_pending_bills(datetime.now(timezone.utc))


def list_payments(user_id: str) -> list[dict]:
    """List paid payments. Admin sees all payments; normal users see their own."""
    admin_ids = {uid.strip() for uid in settings.admin_uids.split(",") if uid.strip()}
    user_is_admin = user_id in admin_ids
    return models.list_payments(user_id=user_id, is_admin=user_is_admin)


def open_exit_gate(session_id: str) -> bool:
    """Send the MQTT 'open' command for a PAID session. True if the broker accepted it.

    Only call this for a session that a payment has completed.
    """
    try:
        mqtt_client.send_exit_gate_open(session_id)
    except mqtt_client.MqttPublishError:
        return False
    session_models.mark_gate_command_sent(session_id)
    return True


def _gate_command_due(session: dict, now: datetime) -> bool:
    """A paid session whose open command has not gone out yet and is still within the window."""
    return (
        session["status"] == "completed"
        and session.get("paymentId") is not None
        and session.get("gateCommandSentAt") is None
        and session.get("exitTime") is not None
        and session["exitTime"] >= now - GATE_COMMAND_WINDOW
    )


def mock_pay(payment_id: str, user_id: str, payload: MockPaymentRequest) -> tuple[dict, bool]:
    try:
        payment, newly_paid = models.pay_and_complete_session_atomic(
            payment_id, payload.amount, user_id, fee_for_stay
        )
    except models.PaymentNotFound:
        raise HTTPException(status_code=404, detail="Payment not found")
    except models.AmountMismatch as error:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Amount does not match the bill (bill is {error.expected} {settings.parking_currency}). "
                "Fetch the latest bill and try again."
            ),
        )
    except models.SessionNotActive:
        raise HTTPException(status_code=409, detail="This parking session is no longer active")
    except models.BillOutOfDate:
        raise HTTPException(
            status_code=409,
            detail=(
                "Parking time has increased since this bill was created. "
                "Present the vehicle at the exit gate again to get an updated bill."
            ),
        )

    # The payment is saved and the session completed. Only NOW is the gate told to open.
    # A repeated request retries the command only if an earlier attempt failed.
    session = session_models.get_session(payment["sessionId"])
    if session is not None and _gate_command_due(session, datetime.now(timezone.utc)):
        gate_sent = open_exit_gate(session["sessionId"])
    else:
        gate_sent = session is not None and session.get("gateCommandSentAt") is not None

    if gate_sent:
        message = "Payment verified. Exit gate command sent."
    else:
        message = (
            "Payment recorded, but the exit gate command could not be sent. "
            "Present the vehicle at the exit gate again, or contact staff."
        )

    result = {
        **payment,
        "openGate": gate_sent,
        "gateCommandSent": gate_sent,
        "sessionStatus": session["status"] if session else "unknown",
        "message": message,
    }
    return result, newly_paid
