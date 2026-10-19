from typing import Literal

from fastapi import APIRouter, Depends

from src.auth import require_device_key
from src.parking_sessions import controller
from src.parking_sessions.schemas import SessionCreate, SessionResponse

# dependencies=[...] applies the device-key check to every endpoint below.
router = APIRouter(
    prefix="/sessions",
    tags=["Parking Sessions"],
    dependencies=[Depends(require_device_key)],
)


@router.post("", response_model=SessionResponse, status_code=201)
def create_session(payload: SessionCreate):
    return controller.create_session(payload)


@router.get("", response_model=list[SessionResponse])
def list_sessions(status: Literal["active", "completed"] | None = None):
    return controller.list_sessions(status)


@router.get("/{session_id}", response_model=SessionResponse)
def get_session(session_id: str):
    return controller.get_session(session_id)