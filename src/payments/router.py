from fastapi import APIRouter, Depends, Path, Response

from src.auth import get_current_user_id, require_admin
from src.payments import controller
from src.payments.schemas import MockPaymentRequest, MockPaymentResponse, PaymentResponse, PendingBillResponse

router = APIRouter(prefix="/payments", tags=["Payments (mock)"])


# NOTE: fixed paths like /pending must be declared before /{payment_id}.
@router.get("", response_model=list[PaymentResponse])
def list_payments(user_id: str = Depends(get_current_user_id)):
    """List paid payments. Admin sees all payments; normal users see their own."""
    return controller.list_payments(user_id)


@router.get("/pending", response_model=list[PendingBillResponse])
def list_pending_bills(admin_id: str = Depends(require_admin)):
    """Admin screen at the parking lot: unpaid bills with their 6-digit codes."""
    return controller.list_pending_bills()


@router.get("/code/{code}", response_model=PaymentResponse)
def lookup_by_code(
    code: str = Path(pattern=r"^[0-9]{6}$"),
    user_id: str = Depends(get_current_user_id),
):
    """The user enters the 6-digit code shown at the parking lot and sees their bill.

    Five wrong codes lock the user out for ten minutes.
    """
    return controller.lookup_by_code(code, user_id)


@router.get("/{payment_id}", response_model=PaymentResponse)
def get_payment(payment_id: str, user_id: str = Depends(get_current_user_id)):
    return controller.get_payment(payment_id)


@router.post("/{payment_id}/mock-pay", response_model=MockPaymentResponse, status_code=201)
def mock_pay(
    payment_id: str,
    payload: MockPaymentRequest,
    response: Response,
    user_id: str = Depends(get_current_user_id),
):
    """MOCK PAYMENT FOR DEMONSTRATION ONLY. No real money is moved.

    On success the bill is marked paid and the parking session is completed in
    one transaction. Then an MQTT "open" command is sent to the exit gate.
    openGate is true only if the broker accepted that command.
    Repeating the request returns the same payment (200) and records nothing new.
    """
    payment, newly_paid = controller.mock_pay(payment_id, user_id, payload)
    if not newly_paid:
        response.status_code = 200
    return payment
