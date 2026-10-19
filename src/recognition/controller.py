import re

import httpx
from fastapi import HTTPException, UploadFile

from src.config import settings
from src.parking_sessions.schemas import VEHICLE_NUMBER_PATTERN, normalize_vehicle_number
from src.recognition import models

MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB
PROVIDER_TIMEOUT_SECONDS = 15


class ProviderError(Exception):
    """The plate-recognition service failed or returned something unusable."""


def detect_image_type(data: bytes) -> str | None:
    """Look at the file's first bytes (not its name) to see if it is a JPEG or PNG."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def call_plate_recognizer(image_bytes: bytes, image_type: str) -> dict:
    """Send the image to Plate Recognizer and return its JSON response.

    Tests replace this function with a fake, so no paid request is made.
    """
    regions = [r.strip() for r in settings.plate_recognizer_regions.split(",") if r.strip()]
    try:
        response = httpx.post(
            settings.plate_recognizer_url,
            headers={"Authorization": f"Token {settings.plate_recognizer_token}"},
            files={"upload": (f"plate.{image_type}", image_bytes, f"image/{image_type}")},
            data={"regions": regions} if regions else None,
            timeout=PROVIDER_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError:
        raise ProviderError("Plate recognition service is unreachable or timed out")

    # The provider answers 201 on success.
    if response.status_code not in (200, 201):
        raise ProviderError(f"Plate recognition service error (provider status {response.status_code})")
    try:
        return response.json()
    except ValueError:
        raise ProviderError("Plate recognition service returned an unexpected response")


def pick_best_result(provider_response: dict) -> tuple[str, float] | None:
    """Return (normalized plate, confidence) of the best result, or None if there is none."""
    try:
        results = provider_response.get("results") or []
        if not results:
            return None
        best = max(results, key=lambda result: float(result["score"]))
        return normalize_vehicle_number(str(best["plate"])), float(best["score"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ProviderError("Plate recognition service returned an unexpected response")


def recognize_plate(upload: UploadFile) -> dict:
    # Fail closed if the server isn't configured.
    if not settings.plate_recognizer_token:
        raise HTTPException(status_code=500, detail="Server is missing PLATE_RECOGNIZER_TOKEN configuration")

    # Read one byte more than the limit, so we can tell "too big" from "just fits".
    image_bytes = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image is too large (maximum 3 MB)")
    if not image_bytes:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    image_type = detect_image_type(image_bytes)
    if image_type is None:
        raise HTTPException(status_code=400, detail="Only JPEG and PNG images are accepted")

    try:
        provider_response = call_plate_recognizer(image_bytes, image_type)
        best = pick_best_result(provider_response)
    except ProviderError as error:
        # Keep a record of the failure, then tell the caller the provider failed.
        failed = models.build_event_document("provider_error", None, None, image_type, len(image_bytes), str(error))
        models.save_event(failed)
        raise HTTPException(status_code=502, detail=str(error))

    if best is None:
        status, plate, confidence = "no_plate_found", None, None
    else:
        plate, confidence = best
        looks_like_a_plate = re.fullmatch(VEHICLE_NUMBER_PATTERN, plate) is not None
        reliable = confidence >= settings.min_plate_confidence and looks_like_a_plate
        status = "recognized" if reliable else "low_confidence"

    event = models.build_event_document(status, plate, confidence, image_type, len(image_bytes))
    return models.save_event(event)


def get_event(event_id: str) -> dict:
    event = models.get_event(event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Recognition event not found")
    return event