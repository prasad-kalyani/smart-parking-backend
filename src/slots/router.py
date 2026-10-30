import asyncio
import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from src.slots import controller
from src.slots.schemas import SeedResponse, SlotCreate, SlotOccupancyUpdate, SlotResponse, SlotUpdate

router = APIRouter(prefix="/slots", tags=["Slots"])


@router.post("", response_model=SlotResponse, status_code=201)
def create_slot(payload: SlotCreate):
    return controller.create_slot(payload)


@router.post("/seed", response_model=SeedResponse)
def seed_demo_slots():
    """Create the four demo slots S1-S4 (skips any that already exist)."""
    return controller.seed_demo_slots()


@router.get("", response_model=list[SlotResponse])
def list_slots():
    return controller.list_slots()


@router.get("/stream")
async def stream_slots():
    """Stream real-time slot occupancy and availability as Server-Sent Events (SSE)."""

    async def event_generator():
        last_data = None
        while True:
            slots = controller.list_slots()
            current_data = json.dumps(slots, default=str)
            if current_data != last_data:
                last_data = current_data
                yield f"data: {current_data}\n\n"
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/{slot_id}", response_model=SlotResponse)
def get_slot(slot_id: str):
    return controller.get_slot(slot_id)


@router.patch("/{slot_id}", response_model=SlotResponse)
def update_slot(slot_id: str, payload: SlotUpdate):
    return controller.update_slot(slot_id, payload)


@router.patch("/{slot_id}/occupancy", response_model=SlotResponse)
def update_slot_occupancy(slot_id: str, payload: SlotOccupancyUpdate):
    """Directly update the isOccupied status of a parking slot."""
    return controller.update_slot_occupancy(slot_id, payload.isOccupied)