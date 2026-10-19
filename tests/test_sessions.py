from src.parking_sessions import models

DEVICE = {"X-Device-Key": "test-device-key"}


def seed(client):
    client.post("/slots/seed")


def start(client, vehicle="MH12AB1234", slot="S1", headers=DEVICE):
    return client.post("/sessions", headers=headers, json={"vehicleNumber": vehicle, "slotId": slot})


def test_create_session_success_and_vehicle_number_is_normalized(client):
    seed(client)
    response = start(client, vehicle="mh 12-ab 1234")
    assert response.status_code == 201
    body = response.json()
    assert body["vehicleNumber"] == "MH12AB1234"
    assert body["slotId"] == "S1"
    assert body["status"] == "active"
    assert body["exitTime"] is None
    assert body["entryTime"]


def test_client_cannot_set_entry_time_or_status(client):
    seed(client)
    response = client.post(
        "/sessions",
        headers=DEVICE,
        json={"vehicleNumber": "MH12AB1234", "slotId": "S1",
              "entryTime": "2000-01-01T00:00:00Z", "status": "completed"},
    )
    body = response.json()
    assert body["status"] == "active"
    assert not body["entryTime"].startswith("2000")


def test_missing_device_key_returns_401(client):
    assert client.get("/sessions").status_code == 401


def test_wrong_device_key_returns_401(client):
    assert client.get("/sessions", headers={"X-Device-Key": "wrong"}).status_code == 401


def test_server_without_configured_key_returns_500(client, monkeypatch):
    monkeypatch.setattr("src.auth.settings.device_api_key", "")
    assert client.get("/sessions", headers=DEVICE).status_code == 500


def test_invalid_vehicle_number_returns_422(client):
    seed(client)
    assert start(client, vehicle="A").status_code == 422
    assert start(client, vehicle="@@@@@@").status_code == 422


def test_missing_slot_returns_404(client):
    assert start(client, slot="S9").status_code == 404


def test_disabled_slot_returns_400(client):
    seed(client)
    client.patch("/slots/S1", json={"isEnabled": False})
    assert start(client).status_code == 400


def test_duplicate_active_vehicle_returns_409(client):
    seed(client)
    assert start(client, vehicle="MH12AB1234", slot="S1").status_code == 201
    # Same vehicle written differently, different slot -> still a duplicate
    assert start(client, vehicle="mh12 ab1234", slot="S2").status_code == 409


def test_slot_already_in_use_returns_409(client):
    seed(client)
    assert start(client, vehicle="MH12AB1234", slot="S1").status_code == 201
    assert start(client, vehicle="MH14CD5678", slot="S1").status_code == 409


def test_different_vehicle_in_different_slot_is_allowed(client):
    seed(client)
    assert start(client, vehicle="MH12AB1234", slot="S1").status_code == 201
    assert start(client, vehicle="MH14CD5678", slot="S2").status_code == 201


def test_get_session_by_id_and_missing_returns_404(client):
    seed(client)
    session_id = start(client).json()["sessionId"]
    assert client.get(f"/sessions/{session_id}", headers=DEVICE).status_code == 200
    assert client.get("/sessions/does-not-exist", headers=DEVICE).status_code == 404


def test_list_sessions_and_status_filter(client):
    seed(client)
    first = start(client, vehicle="MH12AB1234", slot="S1").json()["sessionId"]
    start(client, vehicle="MH14CD5678", slot="S2")
    models.complete_session(first)

    assert len(client.get("/sessions", headers=DEVICE).json()) == 2
    active = client.get("/sessions?status=active", headers=DEVICE).json()
    assert [s["vehicleNumber"] for s in active] == ["MH14CD5678"]
    completed = client.get("/sessions?status=completed", headers=DEVICE).json()
    assert completed[0]["exitTime"] is not None
    assert client.get("/sessions?status=bogus", headers=DEVICE).status_code == 422


def test_completed_session_frees_the_vehicle_and_the_slot(client):
    seed(client)
    session_id = start(client, vehicle="MH12AB1234", slot="S1").json()["sessionId"]
    models.complete_session(session_id)
    assert start(client, vehicle="MH12AB1234", slot="S1").status_code == 201