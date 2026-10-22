from datetime import datetime

from pydantic import BaseModel

from src.payments.schemas import PendingBillResponse


class SlotTotals(BaseModel):
    total: int
    available: int
    occupied: int
    reserved: int
    disabled: int


class PublicSlot(BaseModel):
    slotId: str
    label: str
    state: str  # available | occupied | reserved | disabled


class AvailabilityResponse(BaseModel):
    """Safe for the public site: no plates, no times, nothing about people."""

    generatedAt: datetime
    totals: SlotTotals
    slots: list[PublicSlot]


class AdminSlot(PublicSlot):
    isEnabled: bool
    isOccupied: bool  # the physical sensor state (set by hardware)
    hasActiveSession: bool
    vehicleNumber: str | None = None  # the vehicle whose active session holds this slot


class ActiveSessionView(BaseModel):
    sessionId: str
    vehicleNumber: str
    slotId: str
    entryTime: datetime
    durationMinutes: int
    estimatedFee: int  # what the stay costs right now; the final bill is made at the exit gate
    currency: str


class UpcomingReservation(BaseModel):
    reservationId: str
    slotId: str
    startTime: datetime
    endTime: datetime


class ReservationSummary(BaseModel):
    activeCount: int  # reservations not cancelled and not yet ended
    upcoming: list[UpcomingReservation]  # in progress, or starting within 24 hours


class PaymentSummary(BaseModel):
    pendingCount: int  # bills waiting for payment (their code has not expired)
    paidLast24Hours: int
    collectedLast24Hours: int
    currency: str


class AdminDashboardResponse(BaseModel):
    generatedAt: datetime
    totals: SlotTotals
    slots: list[AdminSlot]
    activeSessions: list[ActiveSessionView]
    pendingBills: list[PendingBillResponse]
    reservations: ReservationSummary
    payments: PaymentSummary