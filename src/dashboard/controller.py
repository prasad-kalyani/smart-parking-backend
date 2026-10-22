from datetime import datetime, timedelta, timezone

from src.config import settings
from src.parking_sessions import controller as session_controller  # reuse the slot_state rule
from src.parking_sessions import models as session_models
from src.payments import controller as payments_controller
from src.payments import models as payment_models
from src.reservations import models as reservation_models
from src.slots import models as slot_models

STATES = ("available", "occupied", "reserved", "disabled")
UPCOMING_HOURS = 24
MAX_UPCOMING = 20


def _slot_rows(now: datetime, active_by_slot: dict) -> list[dict]:
    """One row per slot with its state, computed by the same rule the entry gate uses."""
    slots_in_use = set(active_by_slot)
    rows = []
    for slot in slot_models.list_slots():
        session = active_by_slot.get(slot["slotId"])
        rows.append({
            "slotId": slot["slotId"],
            "label": slot["label"],
            "state": session_controller.slot_state(slot, slots_in_use, now),
            "isEnabled": slot["isEnabled"],
            "isOccupied": slot["isOccupied"],
            "hasActiveSession": session is not None,
            "vehicleNumber": session["vehicleNumber"] if session else None,
        })
    return rows


def _totals(rows: list[dict]) -> dict:
    totals = {"total": len(rows)}
    for state in STATES:
        totals[state] = sum(1 for row in rows if row["state"] == state)
    return totals


def _session_view(session: dict, now: datetime) -> dict:
    seconds = payments_controller.calculate_duration_seconds(session["entryTime"], now)
    return {
        "sessionId": session["sessionId"],
        "vehicleNumber": session["vehicleNumber"],
        "slotId": session["slotId"],
        "entryTime": session["entryTime"],
        "durationMinutes": seconds // 60,
        "estimatedFee": payments_controller.calculate_fee(seconds),
        "currency": settings.parking_currency,
    }


def _reservation_summary(now: datetime) -> dict:
    not_ended = reservation_models.list_not_ended(now)
    horizon = now + timedelta(hours=UPCOMING_HOURS)
    upcoming = sorted(
        (r for r in not_ended if r["startTime"] <= horizon),
        key=lambda r: r["startTime"],
    )[:MAX_UPCOMING]
    return {
        "activeCount": len(not_ended),
        # Only what staff need: no user IDs.
        "upcoming": [
            {
                "reservationId": r["reservationId"],
                "slotId": r["slotId"],
                "startTime": r["startTime"],
                "endTime": r["endTime"],
            }
            for r in upcoming
        ],
    }


def _payment_summary(now: datetime, pending_count: int) -> dict:
    paid = payment_models.list_paid_since(now - timedelta(hours=24))
    return {
        "pendingCount": pending_count,
        "paidLast24Hours": len(paid),
        "collectedLast24Hours": sum(payment["amount"] for payment in paid),
        "currency": settings.parking_currency,
    }


def get_availability() -> dict:
    now = datetime.now(timezone.utc)
    active_by_slot = {s["slotId"]: s for s in session_models.list_sessions("active")}
    rows = _slot_rows(now, active_by_slot)
    return {
        "generatedAt": now,
        "totals": _totals(rows),
        # Only slot id, label and state: no plates, no times, nothing about people.
        "slots": [{"slotId": r["slotId"], "label": r["label"], "state": r["state"]} for r in rows],
    }


def get_admin_dashboard() -> dict:
    now = datetime.now(timezone.utc)
    sessions = session_models.list_sessions("active")
    rows = _slot_rows(now, {s["slotId"]: s for s in sessions})
    pending_bills = payments_controller.list_pending_bills()
    return {
        "generatedAt": now,
        "totals": _totals(rows),
        "slots": rows,
        "activeSessions": [_session_view(s, now) for s in sessions],
        "pendingBills": pending_bills,
        "reservations": _reservation_summary(now),
        "payments": _payment_summary(now, len(pending_bills)),
    }