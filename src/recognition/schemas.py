from datetime import datetime

from pydantic import BaseModel


class RecognitionResponse(BaseModel):
    """Result of one recognition attempt.

    Only status == "recognized" may be trusted by the rest of the system.
    """

    eventId: str
    status: str  # recognized | low_confidence | no_plate_found | provider_error
    plate: str | None = None
    confidence: float | None = None
    errorMessage: str | None = None
    createdAt: datetime