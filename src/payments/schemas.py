from datetime import datetime

from pydantic import BaseModel, Field


class MockPaymentRequest(BaseModel):
    # What the (mock) gateway reports as paid. The server only COMPARES it
    # with its own bill; the amount actually charged always comes from the server.
    amount: int = Field(gt=0, examples=[20])


class PaymentResponse(BaseModel):
    paymentId: str
    sessionId: str
    vehicleNumber: str
    slotId: str
    amount: int  # the amount of this bill
    currency: str
    hourlyRate: int = 20
    durationSeconds: int = 0
    paymentCode: str | None = None
    status: str  # "pending" or "paid"
    method: str | None = None  # "mock" once paid
    paidBy: str | None = None  # Firebase UID of the payer
    paidAt: datetime | None = None
    createdAt: datetime
    updatedAt: datetime


class MockPaymentResponse(PaymentResponse):
    """Returned by the mock-pay endpoint: the payment plus what happened at the gate."""

    openGate: bool  # true only if the MQTT open command was accepted by the broker
    gateCommandSent: bool  # same value, named for clarity
    sessionStatus: str  # "completed" once paid
    message: str


class PendingBillResponse(BaseModel):
    """One unpaid bill with its code, for the admin screen at the parking lot."""

    paymentId: str | None = None
    paymentCode: str
    vehicleNumber: str
    slotId: str
    amount: int
    currency: str
    durationSeconds: int
    codeExpiresAt: datetime
