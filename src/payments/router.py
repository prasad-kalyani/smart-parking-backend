from fastapi import APIRouter, Depends, Response

from src.auth import get_current_user_id
from src.payments import controller
from src.payments.schemas import MockPaymentRequest, MockPaymentResponse, PaymentResponse

router = APIRouter(prefix="/payments", tags=["Payments (mock)"])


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