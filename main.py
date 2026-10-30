from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.config import settings
from src.dashboard.router import router as dashboard_router
from src.devices.router import router as devices_router
from src.parking_sessions.router import router as sessions_router
from src.payments.router import router as payments_router
from src.recognition.router import router as recognition_router
from src.reservations.router import router as reservations_router
from src.slots.router import router as slots_router

app = FastAPI(title=settings.app_name, debug=settings.debug)

# Enable CORS for browser frontend clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(slots_router)
app.include_router(reservations_router)
app.include_router(sessions_router)
app.include_router(recognition_router)
app.include_router(payments_router)
app.include_router(dashboard_router)
app.include_router(devices_router)


@app.get("/health", tags=["Health"])
def health_check():
    """Simple check that the backend is running."""
    return {"status": "ok", "app": settings.app_name, "environment": settings.app_env}
