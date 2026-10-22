from math import ceil

from fastapi import HTTPException

from src.config import settings
from src.payments import models
from src.payments.schemas import MockPaymentRequest


def calculate_fee(duration_seconds: int) -> int:
    """Charge per started hour, minimum one hour. The rate comes from settings."""
    hours = max(1, ceil(duration_seconds / 3600))
    return hours * settings.parking_hourly_rate


def amount_already_paid(session_id: str) -> int:
    """Total of all PAID bills for this session."""
    return sum(p["amount"] for p in models.list_for_session(session_id) if p["status"] == "paid")


def request_payment(session: dict, duration_seconds: int, amount_due: int) -> dict:
    """Create (or refresh) the session's pending bill for the amount still due."""
    data = models.build_payment_document(session, duration_seconds, amount_due)
    return models.upsert_pending_bill(data)


def get_payment(payment_id: str) -> dict:
    payment = models.get_payment(payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


def mock_pay(payment_id: str, user_id: str, payload: MockPaymentRequest) -> tuple[dict, bool]:
    try:
        return models.pay_atomic(payment_id, payload.amount, user_id)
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