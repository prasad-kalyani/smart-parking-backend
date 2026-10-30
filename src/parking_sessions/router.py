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


@router.post("/reset-active")
def reset_active_sessions():
    """Testing helper: marks all active sessions completed so slots become free."""
    return controller.reset_active_sessions()


@router.post("/entry", response_model=EntryResponse)
def vehicle_entry(image: UploadFile = File(...)):
    """Entry gate photo: recognize the plate, assign a slot, store the session.

    Once the session is stored, an MQTT "open" command is sent to the entry gate.
    openGate is true only if the broker accepted that command. If the command
    failed, photographing the vehicle again within 15 minutes retries it.
    """
    return controller.process_entry(image)


@router.post("/exit", response_model=ExitResponse)
def vehicle_exit(image: UploadFile = File(...)):
    """Exit gate photo: recognize the plate, find the active session, create the bill.

    Nothing is sent to the gate here. The exit gate opens through an MQTT command
    that is published when the bill is paid. This endpoint only retries that
    command for a vehicle that has already paid but whose command failed.
    """
    return controller.process_exit(image)


@router.get("", response_model=list[SessionResponse])
def list_sessions(status: Literal["active", "completed"] | None = None):
    return controller.list_sessions(status)


@router.get("/{session_id}", response_model=SessionResponse)
def get_session(session_id: str):
    return controller.get_session(session_id)