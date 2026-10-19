from datetime import datetime, timedelta, timezone

from src.recognition.controller import ProviderError

DEVICE = {"X-Device-Key": "test-device-key"}
ALICE = {"Authorization": "Bearer token-alice"}
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 10


def mock_plate(monkeypatch, plate="mh12ab1234", score=0.95):
    """Pretend Plate Recognizer saw this plate (or nothing, if plate is None)."""
    response = {"results": [{"plate": plate, "score": score}] if plate else []}
    monkeypatch.setattr(
        "src.recognition.controller.call_plate_recognizer", lambda *args, **kwargs: response
    )


def gate(client, path, headers=DEVICE):
    return client.post(path, headers=headers, files={"image": ("car.jpg", JPEG, "image/jpeg")})


def enter(client):
    return gate(client, "/sessions/entry")


def leave(client):
    return gate(client, "/sessions/exit")


def seed(client):
    client.post("/slots/seed")


def reserve(client, slot, start_minutes, end_minutes):
    now = datetime.now(timezone.utc)
    return client.post("/reservations", headers=ALICE, json={
        "slotId": slot,
        "startTime": (now + timedelta(minutes=start_minutes)).isoformat(),
        "endTime": (now + timedelta(minutes=end_minutes)).isoformat(),
    })


# ----------------------------- entry -----------------------------

def test_entry_allowed_assigns_first_free_slot(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    response = enter(client)
    assert response.status_code == 200
    body = response.json()
    assert body["openGate"] is True
    assert body["reason"] == "entry_allowed"
    assert body["plate"] == "MH12AB1234"
    assert body["slotId"] == "S1"

    session = client.get(f"/sessions/{body['sessionId']}", headers=DEVICE).json()
    assert session["status"] == "active"
    assert session["vehicleNumber"] == "MH12AB1234"


def test_second_vehicle_gets_the_next_slot(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch, "mh12ab1234")
    assert enter(client).json()["slotId"] == "S1"
    mock_plate(monkeypatch, "mh14cd5678")
    assert enter(client).json()["slotId"] == "S2"


def test_unrecognized_or_low_confidence_plate_never_opens_gate(client, monkeypatch):
    seed(client)
    for plate, score in [(None, 0), ("mh12ab1234", 0.5)]:
        mock_plate(monkeypatch, plate, score)
        body = enter(client).json()
        assert body["openGate"] is False
        assert body["reason"] == "plate_not_recognized"
        assert body["plate"] is None
    assert client.get("/sessions", headers=DEVICE).json() == []


def test_vehicle_already_inside_is_denied(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    assert enter(client).json()["openGate"] is True
    second = enter(client).json()
    assert second["openGate"] is False
    assert second["reason"] == "vehicle_already_inside"
    assert len(client.get("/sessions", headers=DEVICE).json()) == 1


def test_no_slot_available_when_all_slots_are_taken(client, monkeypatch):
    seed(client)
    for number in range(4):
        mock_plate(monkeypatch, f"MH01AA000{number}")
        assert enter(client).json()["openGate"] is True
    mock_plate(monkeypatch, "MH01AA0009")
    body = enter(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "no_slot_available"


def test_disabled_and_occupied_slots_are_skipped(client, monkeypatch):
    seed(client)
    client.patch("/slots/S1", json={"isEnabled": False})
    client.fake_db.collections["parkingSlots"]["S2"]["isOccupied"] = True  # hardware sets this later
    mock_plate(monkeypatch)
    assert enter(client).json()["slotId"] == "S3"


def test_slot_reserved_soon_is_skipped(client, monkeypatch):
    seed(client)
    assert reserve(client, "S1", start_minutes=10, end_minutes=70).status_code == 201
    mock_plate(monkeypatch)
    assert enter(client).json()["slotId"] == "S2"


def test_reservation_far_in_the_future_does_not_block(client, monkeypatch):
    seed(client)
    assert reserve(client, "S1", start_minutes=180, end_minutes=240).status_code == 201
    mock_plate(monkeypatch)
    assert enter(client).json()["slotId"] == "S1"


def test_entry_requires_device_key(client):
    response = client.post("/sessions/entry", files={"image": ("car.jpg", JPEG, "image/jpeg")})
    assert response.status_code == 401


def test_entry_with_invalid_image_returns_400(client):
    response = client.post(
        "/sessions/entry", headers=DEVICE, files={"image": ("x.txt", b"hello", "text/plain")}
    )
    assert response.status_code == 400


def test_entry_provider_failure_returns_502_and_creates_no_session(client, monkeypatch):
    seed(client)

    def failing(*args, **kwargs):
        raise ProviderError("Plate recognition service is unreachable or timed out")

    monkeypatch.setattr("src.recognition.controller.call_plate_recognizer", failing)
    assert enter(client).status_code == 502
    assert client.get("/sessions", headers=DEVICE).json() == []


# ----------------------------- exit -----------------------------

def test_exit_reports_duration_and_keeps_gate_closed_until_payment(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    session_id = enter(client).json()["sessionId"]

    # Pretend the car entered 2.5 hours ago.
    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["entryTime"] = datetime.now(timezone.utc) - timedelta(hours=2, minutes=30)

    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "payment_required"
    assert body["sessionId"] == session_id
    assert body["slotId"] == "S1"
    assert body["durationMinutes"] == 150
    assert body["durationSeconds"] >= 9000
    # Exit is read-only for now: the session is still active.
    assert client.get(f"/sessions/{session_id}", headers=DEVICE).json()["status"] == "active"


def test_exit_without_active_session(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "no_active_session"
    assert body["sessionId"] is None


def test_exit_with_unrecognized_plate(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch, None)
    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "plate_not_recognized"


def test_exit_requires_device_key(client):
    response = client.post("/sessions/exit", files={"image": ("car.jpg", JPEG, "image/jpeg")})
    assert response.status_code == 401