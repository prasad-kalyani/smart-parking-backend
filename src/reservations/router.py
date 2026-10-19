from fastapi import APIRouter, Depends

from src.auth import get_current_user_id
from src.reservations import controller
from src.reservations.schemas import ReservationCreate, ReservationResponse

router = APIRouter(prefix="/reservations", tags=["Reservations"])


@router.post("", response_model=ReservationResponse, status_code=201)
def create_reservation(payload: ReservationCreate, user_id: str = Depends(get_current_user_id)):
    return controller.create_reservation(user_id, payload)


@router.get("", response_model=list[ReservationResponse])
def list_my_reservations(user_id: str = Depends(get_current_user_id)):
    return controller.list_my_reservations(user_id)


@router.get("/{reservation_id}", response_model=ReservationResponse)
def get_my_reservation(reservation_id: str, user_id: str = Depends(get_current_user_id)):
    return controller.get_my_reservation(user_id, reservation_id)


@router.post("/{reservation_id}/cancel", response_model=ReservationResponse)
def cancel_my_reservation(reservation_id: str, user_id: str = Depends(get_current_user_id)):
    return controller.cancel_my_reservation(user_id, reservation_id)