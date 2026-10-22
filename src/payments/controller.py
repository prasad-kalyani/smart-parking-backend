from datetime import datetime
from math import ceil

from fastapi import HTTPException

from src.config import settings
from src.payments import models
from src.payments.schemas import MockPaymentRequest


def calculate_duration_seconds(entry_time: datetime, now: datetime) -> int:
    return max(0, int((now - entry_time).total_seconds()))


def calculate_fee(duration_seconds: int) -> int:
    """Charge per started hour, minimum one hour. The rate comes from settings."""
    hours = max(1, ceil(duration_seconds / 3600))
    return hours * settings.parking_hourly_rate


def fee_for_stay(entry_time: datetime, now: datetime) -> int:
    return calculate_fee(calculate_duration_seconds(entry_time, now))


def request_payment(session: dict, duration_seconds: int, amount_due: int) -> dict:
    """Create (or refresh) the session's pending bill."""
    data = models.build_payment_document(session, duration_seconds, amount_due)
    return models.upsert_pending_bill(data)


def get_payment(payment_id: str) -> dict:
    payment = models.get_payment(payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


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

    # The bill is paid and its session is completed, so exit is authorized.
    result = {
        **payment,
        "openGate": True,
        "sessionStatus": "completed",
        "message": "Payment verified. Parking session completed; exit is authorized.",
    }
    return result, newly_paid