from fastapi import APIRouter, Depends

from src.auth import require_device_key
from src.devices import controller
from src.devices.schemas import SlotReadingsRequest, SlotReadingsResponse

# Every endpoint here is for trusted devices and needs the X-Device-Key header.
router = APIRouter(
    prefix="/devices",
    tags=["Devices"],
    dependencies=[Depends(require_device_key)],
)


@router.post("/slot-readings", response_model=SlotReadingsResponse)
def submit_slot_readings(payload: SlotReadingsRequest):
    """The ESP32 reports ultrasonic distances; the backend decides which slots are occupied."""
    return controller.process_slot_readings(payload)


@router.post("/gate/entry/open")
def trigger_entry_gate_open():
    """Manual test endpoint: publishes an MQTT 'open' command to the entry gate."""
    import uuid
    from src import mqtt_client

    test_session_id = f"manual-{uuid.uuid4().hex[:8]}"
    mqtt_client.send_entry_gate_open(test_session_id)
    return {
        "status": "ok",
        "command": "open",
        "gate": "entry",
        "sessionId": test_session_id,
        "message": "Entry gate open command published via MQTT",
    }