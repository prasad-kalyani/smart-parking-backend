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
    amount: int  # amount of this bill (what is still due, or what was paid)
    currency: str
    hourlyRate: int
    durationSeconds: int
    status: str  # "pending" or "paid"
    method: str | None = None  # "mock" once paid
    paidBy: str | None = None  # Firebase UID of the payer
    paidAt: datetime | None = None
    createdAt: datetime
    updatedAt: datetime