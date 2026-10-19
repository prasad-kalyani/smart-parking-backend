from fastapi import APIRouter, Depends, File, UploadFile

from src.auth import require_device_key
from src.recognition import controller
from src.recognition.schemas import RecognitionResponse

router = APIRouter(
    prefix="/recognition",
    tags=["Recognition"],
    dependencies=[Depends(require_device_key)],
)


@router.post("", response_model=RecognitionResponse, status_code=201)
def recognize_plate(image: UploadFile = File(...)):
    """Upload a JPEG/PNG photo of a vehicle. Only status 'recognized' is reliable."""
    return controller.recognize_plate(image)


@router.get("/events/{event_id}", response_model=RecognitionResponse)
def get_event(event_id: str):
    return controller.get_event(event_id)