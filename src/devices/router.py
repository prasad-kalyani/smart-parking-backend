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