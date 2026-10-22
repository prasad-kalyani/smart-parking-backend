from typing import Literal

from fastapi import APIRouter, Depends, File, UploadFile

from src.auth import require_device_key
from src.parking_sessions import controller
from src.parking_sessions.schemas import EntryResponse, ExitResponse, SessionCreate, SessionResponse

# dependencies=[...] applies the device-key check to every endpoint below.
router = APIRouter(
    prefix="/sessions",
    tags=["Parking Sessions"],
    dependencies=[Depends(require_device_key)],
)


@router.post("", response_model=SessionResponse, status_code=201)
def create_session(payload: SessionCreate):
    return controller.create_session(payload)


@router.post("/entry", response_model=EntryResponse)
def vehicle_entry(image: UploadFile = File(...)):
    """Entry gate: recognize the plate, assign a slot, start a session.

    The device must open the gate only when openGate is true.
    """
    return controller.process_entry(image)


@router.post("/exit", response_model=ExitResponse)
def vehicle_exit(image: UploadFile = File(...)):
    """Exit gate: recognize the plate and check payment.

    If the stay is not fully paid, a pending bill is created and the gate stays
    closed (payment_required). Once paid, the session is completed and openGate is true.
    """
    return controller.process_exit(image)


@router.get("", response_model=list[SessionResponse])
def list_sessions(status: Literal["active", "completed"] | None = None):
    return controller.list_sessions(status)


@router.get("/{session_id}", response_model=SessionResponse)
def get_session(session_id: str):
    return controller.get_session(session_id)