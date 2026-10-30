from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, UploadFile

from src import mqtt_client
from src.config import settings
from src.parking_sessions import models
from src.parking_sessions.schemas import SessionCreate
from src.payments import controller as payments_controller  # reuse Feature 7
from src.recognition import controller as recognition_controller  # reuse Feature 5
from src.reservations import models as reservation_models  # reuse Feature 3
from src.slots import models as slot_models  # reuse Feature 2

# A walk-in cannot take a slot that someone has reserved starting within this time.
RESERVATION_BUFFER = timedelta(minutes=30)
# If the entry gate command failed, a new photo within this time retries it.
ENTRY_COMMAND_WINDOW = timedelta(minutes=15)


def create_session(payload: SessionCreate) -> dict:
    slot = slot_models.get_slot(payload.slotId)
    if slot is None:
        raise HTTPException(status_code=404, detail=f"Slot {payload.slotId} not found")
    if not slot["isEnabled"]:
        raise HTTPException(
            status_code=400, detail=f"Slot {payload.slotId} is not enabled"
        )

    data = models.build_session_document(payload.vehicleNumber, payload.slotId)
    try:
        models.create_session_atomic(data)
    except models.SessionConflict as error:
        raise HTTPException(status_code=409, detail=str(error))
    return data


def list_sessions(status: str | None) -> list[dict]:
    return models.list_sessions(status)


def get_session(session_id: str) -> dict:
    session = models.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


# ---------------------------------------------------------------------------
# Entry and exit
# ---------------------------------------------------------------------------


def _slot_is_reserved_soon(slot_id: str, now: datetime) -> bool:
    """True if an active reservation covers this slot now or within the buffer."""
    for reservation in reservation_models.list_active_for_slot(slot_id):
        if (
            reservation["startTime"] <= now + RESERVATION_BUFFER
            and reservation["endTime"] > now
        ):
            return True
    return False


def slot_state(slot: dict, slots_in_use: set[str], now: datetime) -> str:
    """One word for what a slot is right now: disabled, occupied, reserved or available.

    Entry uses this to pick a slot and the dashboard uses it to show the same
    state, so the two can never disagree.
    """
    if not slot["isEnabled"]:
        return "disabled"
    # "occupied": the sensor sees a car (set by hardware) or an active session holds the slot.
    if slot["isOccupied"] or slot["slotId"] in slots_in_use:
        return "occupied"
    if _slot_is_reserved_soon(slot["slotId"], now):
        return "reserved"
    return "available"


def _choose_slot(now: datetime) -> str | None:
    """Pick the first slot (S1, S2, ...) that is available."""
    slots_in_use = {s["slotId"] for s in models.list_sessions("active")}
    for slot in slot_models.list_slots():  # already sorted by slotId
        if slot_state(slot, slots_in_use, now) == "available":
            return slot["slotId"]
    return None


def _entry_result(
    event: dict, open_gate: bool, reason: str, message: str, session: dict | None = None
) -> dict:
    return {
        "openGate": open_gate,
        "reason": reason,
        "message": message,
        "eventId": event["eventId"],
        # Only a "recognized" plate is trusted, so never echo an unreliable one.
        "plate": event["plate"] if event["status"] == "recognized" else None,
        "slotId": session["slotId"] if session else None,
        "sessionId": session["sessionId"] if session else None,
        "entryTime": session["entryTime"] if session else None,
    }


import logging

logger = logging.getLogger("smart_parking")


def reset_active_sessions() -> dict:
    """Helper to close all active sessions for testing and development."""
    active = models.list_sessions("active")
    for s in active:
        models.complete_session(s["sessionId"])
    logger.info("Closed %d active sessions", len(active))
    return {"message": f"Closed {len(active)} active sessions", "clearedCount": len(active)}


def _open_entry_gate(session_id: str) -> bool:
    """Send the MQTT 'open' command for the entry gate. True if the broker accepted it.

    Only call this AFTER the session has been stored in Firestore.
    """
    try:
        mqtt_client.send_entry_gate_open(session_id)
        logger.info(
            "Published entry gate OPEN command for session %s to topic %s",
            session_id,
            settings.mqtt_entry_gate_topic,
        )
    except mqtt_client.MqttPublishError as error:
        logger.error(
            "Failed to publish MQTT entry gate command for session %s: %s",
            session_id,
            error,
        )
        return False
    models.mark_entry_gate_command_sent(session_id)
    return True


def _finish_entry(event: dict, session: dict) -> dict:
    """The session is stored: tell the entry gate to open and report what happened."""
    if _open_entry_gate(session["sessionId"]):
        return _entry_result(
            event,
            True,
            "entry_allowed",
            f"Entry allowed. Please park in slot {session['slotId']}.",
            session,
        )
    return _entry_result(
        event,
        False,
        "gate_command_failed",
        "Your parking session was created, but the gate command could not be sent. "
        "Please present the vehicle again.",
        session,
    )


def process_entry(upload: UploadFile) -> dict:
    logger.info("Received vehicle entry photo, processing plate recognition...")
    # Step 1: recognize the plate (may raise 400/413/502 for bad image or provider outage).
    event = recognition_controller.recognize_plate(upload)
    if event["status"] != "recognized":
        logger.warning("Plate recognition not reliable: status=%s, plate=%s", event["status"], event.get("plate"))
        return _entry_result(
            event,
            False,
            "plate_not_recognized",
            "Plate not clearly recognized. Please reposition the vehicle and try again.",
        )
    plate = event["plate"]
    logger.info("Recognized vehicle plate: %s (confidence: %s)", plate, event.get("confidence"))
    now = datetime.now(timezone.utc)

    # Step 2: the vehicle must not already be parked.
    existing = models.get_active_session_for_vehicle(plate)
    if existing is not None:
        # An earlier attempt may have stored the session but failed to send the gate
        # command. Retry the command (never create a second session), within the window.
        if (
            existing.get("entryGateCommandSentAt") is None
            and existing["entryTime"] >= now - ENTRY_COMMAND_WINDOW
        ):
            logger.info("Vehicle %s already has session %s without gate confirmation, retrying gate open...", plate, existing["sessionId"])
            return _finish_entry(event, existing)
        logger.warning("Vehicle %s already has an active session (%s)", plate, existing["sessionId"])
        return _entry_result(
            event,
            False,
            "vehicle_already_inside",
            "This vehicle already has an active parking session.",
        )

    # Step 3: find a free slot.
    slot_id = _choose_slot(now)
    if slot_id is None:
        logger.warning("No slot available for vehicle %s", plate)
        return _entry_result(
            event, False, "no_slot_available", "No parking slot is available right now."
        )
    logger.info("Allocated slot %s for vehicle %s", slot_id, plate)

    # Step 4: store the session (atomic check inside).
    session = models.build_session_document(plate, slot_id)
    try:
        models.create_session_atomic(session)
        logger.info("Created active parking session %s for slot %s", session["sessionId"], slot_id)
    except models.SessionConflict:
        logger.warning("Slot %s conflict during session creation", slot_id)
        return _entry_result(
            event,
            False,
            "slot_conflict",
            "The slot was taken at the same moment. Please try again.",
        )

    # Step 5: the data is stored, so only NOW is the entry gate told to open.
    return _finish_entry(event, session)


def _exit_result(
    event: dict,
    open_gate: bool,
    reason: str,
    message: str,
    session: dict | None = None,
    duration_seconds: int | None = None,
    bill: dict | None = None,
) -> dict:
    return {
        "openGate": open_gate,
        "reason": reason,
        "message": message,
        "eventId": event["eventId"],
        "plate": event["plate"] if event["status"] == "recognized" else None,
        "sessionId": session["sessionId"] if session else None,
        "slotId": session["slotId"] if session else None,
        "entryTime": session["entryTime"] if session else None,
        "exitTime": session.get("exitTime") if session else None,
        "durationSeconds": duration_seconds,
        "durationMinutes": (
            duration_seconds // 60 if duration_seconds is not None else None
        ),
        "paymentId": bill["paymentId"] if bill else None,
        "paymentCode": bill.get("paymentCode") if bill else None,
        "amountDue": bill["amount"] if bill else None,
        "currency": bill["currency"] if bill else None,
    }


def process_exit(upload: UploadFile) -> dict:
    event = recognition_controller.recognize_plate(upload)
    if event["status"] != "recognized":
        return _exit_result(
            event,
            False,
            "plate_not_recognized",
            "Plate not clearly recognized. Please reposition the vehicle and try again.",
        )
    plate = event["plate"]
    now = datetime.now(timezone.utc)

    session = models.get_active_session_for_vehicle(plate)

    if session is None:
        # No active session. Paying completes the session and sends the MQTT open
        # command. If that command could not be sent, the paid vehicle can be
        # recognized again here, and we retry it.
        paid_session = models.find_session_awaiting_exit(
            plate, now - payments_controller.GATE_COMMAND_WINDOW
        )
        if paid_session is None:
            return _exit_result(
                event,
                False,
                "no_active_session",
                "No active parking session found for this vehicle.",
            )

        duration_seconds = payments_controller.calculate_duration_seconds(
            paid_session["entryTime"], paid_session["exitTime"]
        )
        if payments_controller.open_exit_gate(paid_session["sessionId"]):
            return _exit_result(
                event,
                True,
                "exit_allowed",
                "Payment verified. Exit gate command sent.",
                paid_session,
                duration_seconds,
            )
        return _exit_result(
            event,
            False,
            "gate_command_failed",
            "Payment verified, but the gate command could not be sent. Please contact staff.",
            paid_session,
            duration_seconds,
        )

    # Active session: it has not been paid. Create (or refresh) the bill. Nothing is sent to the gate.
    duration_seconds = payments_controller.calculate_duration_seconds(
        session["entryTime"], now
    )
    fee_now = payments_controller.calculate_fee(duration_seconds)
    bill = payments_controller.request_payment(session, duration_seconds, fee_now)
    message = f"Payment of {bill['amount']} {bill['currency']} is required before exit."
    return _exit_result(
        event, False, "payment_required", message, session, duration_seconds, bill
    )
