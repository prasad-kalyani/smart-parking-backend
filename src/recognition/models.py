from datetime import datetime, timezone

from src.config import get_db

COLLECTION = "recognitionEvents"


def _events():
    return get_db().collection(COLLECTION)


def build_event_document(
    status: str,
    plate: str | None,
    confidence: float | None,
    image_type: str,
    image_size: int,
    error_message: str | None = None,
) -> dict:
    """The structure of one document in the recognitionEvents collection."""
    return {
        "status": status,
        "plate": plate,
        "confidence": confidence,
        "imageType": image_type,
        "imageSizeBytes": image_size,
        "errorMessage": error_message,
        "createdAt": datetime.now(timezone.utc),  # server-generated timestamp
    }


def save_event(data: dict) -> dict:
    ref = _events().document()  # Firestore creates a unique ID
    data["eventId"] = ref.id
    ref.create(data)
    return data


def get_event(event_id: str) -> dict | None:
    snapshot = _events().document(event_id).get()
    return snapshot.to_dict() if snapshot.exists else None