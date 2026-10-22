from fastapi import APIRouter, Depends

from src.auth import require_admin
from src.dashboard import controller
from src.dashboard.schemas import AdminDashboardResponse, AvailabilityResponse

# Every endpoint here only READS data. Nothing on this router can change
# slot occupancy, sessions or payments.
router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/availability", response_model=AvailabilityResponse)
def availability():
    """Public parking availability (no login). Shows no plates or personal data."""
    return controller.get_availability()


@router.get("/admin", response_model=AdminDashboardResponse)
def admin_dashboard(admin_id: str = Depends(require_admin)):
    """Admin screen: slots, parked vehicles, bills with codes, reservations, payments."""
    return controller.get_admin_dashboard()