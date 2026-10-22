import copy
from datetime import datetime, timedelta, timezone

DEVICE = {"X-Device-Key": "test-device-key"}
ALICE = {"Authorization": "Bearer token-alice"}
ADMIN = {"Authorization": "Bearer token-admin1"}
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 10


def mock_plate(monkeypatch, plate="mh12ab1234", score=0.95):
    response = {"results": [{"plate": plate, "score": score}]}
    monkeypatch.setattr(
        "src.recognition.controller.call_plate_recognizer", lambda *args, **kwargs: response
    )


def gate(client, path):
    return client.post(path, headers=DEVICE, files={"image": ("car.jpg", JPEG, "image/jpeg")})


def enter(client):
    return gate(client, "/sessions/entry")


def leave(client):
    return gate(client, "/sessions/exit")


def seed(client):
    client.post("/slots/seed")


def park(client, monkeypatch, minutes_ago=150):
    """Seed slots, let the car in, then pretend it entered `minutes_ago` minutes ago."""
    seed(client)
    mock_plate(monkeypatch)
    session_id = enter(client).json()["sessionId"]
    client.mqtt_messages.clear()  # forget the entry gate command
    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["entryTime"] = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return session_id


def reserve(client, slot, start_minutes, end_minutes):
    now = datetime.now(timezone.utc)
    return client.post("/reservations", headers=ALICE, json={
        "slotId": slot,
        "startTime": (now + timedelta(minutes=start_minutes)).isoformat(),
        "endTime": (now + timedelta(minutes=end_minutes)).isoformat(),
    })


def availability(client):
    return client.get("/dashboard/availability")  # no login needed


def admin_view(client, headers=ADMIN):
    return client.get("/dashboard/admin", headers=headers)


def test_availability_is_public_and_lists_every_slot(client):
    seed(client)
    response = availability(client)
    assert response.status_code == 200
    body = response.json()
    assert body["totals"] == {"total": 4, "available": 4, "occupied": 0, "reserved": 0, "disabled": 0}
    assert [slot["slotId"] for slot in body["slots"]] == ["S1", "S2", "S3", "S4"]
    assert all(slot["state"] == "available" for slot in body["slots"])
    assert "generatedAt" in body


def test_slot_states_reflect_disabled_occupied_session_and_reservation(client, monkeypatch):
    seed(client)
    client.patch("/slots/S1", json={"isEnabled": False})
    client.fake_db.collections["parkingSlots"]["S2"]["isOccupied"] = True  # hardware sets this later
    mock_plate(monkeypatch)
    assert enter(client).json()["slotId"] == "S3"  # the first slot that is really available
    assert reserve(client, "S4", 10, 70).status_code == 201

    body = availability(client).json()
    states = {slot["slotId"]: slot["state"] for slot in body["slots"]}
    assert states == {"S1": "disabled", "S2": "occupied", "S3": "occupied", "S4": "reserved"}
    assert body["totals"] == {"total": 4, "available": 0, "occupied": 2, "reserved": 1, "disabled": 1}


def test_public_availability_never_reveals_plates(client, monkeypatch):
    park(client, monkeypatch)
    response = availability(client)
    assert "MH12AB1234" not in response.text
    for slot in response.json()["slots"]:
        assert set(slot) == {"slotId", "label", "state"}


def test_admin_dashboard_requires_an_admin(client):
    assert client.get("/dashboard/admin").status_code == 401
    assert admin_view(client, headers=ALICE).status_code == 403
    assert admin_view(client, headers=ADMIN).status_code == 200


def test_admin_dashboard_shows_active_sessions_with_estimated_fee(client, monkeypatch):
    park(client, monkeypatch, minutes_ago=150)
    body = admin_view(client).json()

    session = body["activeSessions"][0]
    assert session["vehicleNumber"] == "MH12AB1234"
    assert session["slotId"] == "S1"
    assert session["durationMinutes"] == 150
    assert session["estimatedFee"] == 60
    assert session["currency"] == "INR"

    slot = body["slots"][0]
    assert slot["slotId"] == "S1"
    assert slot["state"] == "occupied"
    assert slot["hasActiveSession"] is True
    assert slot["vehicleNumber"] == "MH12AB1234"
    assert body["totals"]["occupied"] == 1
    assert body["totals"]["available"] == 3


def test_admin_dashboard_shows_pending_bills_and_payment_summary(client, monkeypatch):
    park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]

    body = admin_view(client).json()
    assert len(body["pendingBills"]) == 1
    assert body["pendingBills"][0]["paymentCode"] == code
    assert body["payments"] == {
        "pendingCount": 1, "paidLast24Hours": 0, "collectedLast24Hours": 0, "currency": "INR",
    }

    bill = client.get(f"/payments/code/{code}", headers=ALICE).json()
    paid = client.post(
        f"/payments/{bill['paymentId']}/mock-pay", headers=ALICE, json={"amount": bill["amount"]}
    )
    assert paid.status_code == 201

    body = admin_view(client).json()
    assert body["pendingBills"] == []
    assert body["activeSessions"] == []
    assert body["payments"] == {
        "pendingCount": 0, "paidLast24Hours": 1, "collectedLast24Hours": 60, "currency": "INR",
    }


def test_admin_dashboard_reservation_summary_skips_ended_reservations(client):
    seed(client)
    reserve(client, "S2", 10, 70)
    reserve(client, "S3", 180, 240)
    ended = reserve(client, "S4", 300, 360).json()
    # Make the third reservation look like it ended an hour ago.
    reservations = client.fake_db.collections["reservations"]
    reservations[ended["reservationId"]]["endTime"] = datetime.now(timezone.utc) - timedelta(hours=1)

    summary = admin_view(client).json()["reservations"]
    assert summary["activeCount"] == 2
    assert [r["slotId"] for r in summary["upcoming"]] == ["S2", "S3"]
    assert all("userId" not in r for r in summary["upcoming"])


def test_dashboard_never_changes_any_data(client, monkeypatch):
    park(client, monkeypatch)
    leave(client)
    reserve(client, "S2", 10, 70)

    before = copy.deepcopy(client.fake_db.collections)
    availability(client)
    admin_view(client)
    assert client.fake_db.collections == before


def test_dashboard_works_on_an_empty_system(client):
    body = availability(client).json()
    assert body["slots"] == []
    assert body["totals"] == {"total": 0, "available": 0, "occupied": 0, "reserved": 0, "disabled": 0}

    admin = admin_view(client).json()
    assert admin["slots"] == []
    assert admin["activeSessions"] == []
    assert admin["pendingBills"] == []
    assert admin["reservations"] == {"activeCount": 0, "upcoming": []}
    assert admin["payments"]["paidLast24Hours"] == 0