import pytest

DEVICE = {"X-Device-Key": "test-device-key"}
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 10


@pytest.fixture(autouse=True)
def pin_threshold(monkeypatch):
    """Tests must not depend on the developer's real .env value."""
    monkeypatch.setattr("src.config.settings.slot_occupied_distance_cm", 15.0)


def seed(client):
    client.post("/slots/seed")


def report(client, readings, headers=DEVICE):
    body = {"readings": [{"slotId": slot, "distanceCm": distance} for slot, distance in readings]}
    return client.post("/devices/slot-readings", headers=headers, json=body)


def slot(client, slot_id):
    return client.get(f"/slots/{slot_id}").json()


def test_reading_marks_a_slot_occupied_then_free(client):
    seed(client)

    first = report(client, [("S1", 8.0)])
    assert first.status_code == 200
    assert first.json()["results"] == [{"slotId": "S1", "outcome": "changed", "isOccupied": True}]
    assert slot(client, "S1")["isOccupied"] is True

    second = report(client, [("S1", 40.0)])
    assert second.json()["results"][0] == {"slotId": "S1", "outcome": "changed", "isOccupied": False}
    assert slot(client, "S1")["isOccupied"] is False


def test_unchanged_reading_does_not_write_to_the_database(client):
    seed(client)
    report(client, [("S1", 8.0)])
    slots = client.fake_db.collections["parkingSlots"]
    updated_at = slots["S1"]["updatedAt"]

    again = report(client, [("S1", 9.5)])
    assert again.json()["results"][0]["outcome"] == "unchanged"
    assert slots["S1"]["updatedAt"] == updated_at  # no write happened


def test_threshold_boundary_is_strictly_below(client):
    seed(client)
    assert report(client, [("S1", 15.0)]).json()["results"][0]["isOccupied"] is False
    assert report(client, [("S1", 14.9)]).json()["results"][0]["isOccupied"] is True


def test_no_echo_keeps_the_current_state(client):
    seed(client)
    report(client, [("S1", 8.0)])

    response = report(client, [("S1", None)])
    assert response.status_code == 200
    assert response.json()["results"][0] == {"slotId": "S1", "outcome": "no_echo", "isOccupied": True}
    assert slot(client, "S1")["isOccupied"] is True


def test_unknown_slot_is_reported_but_the_rest_is_processed(client):
    seed(client)
    response = report(client, [("S1", 8.0), ("S9", 8.0)])
    assert response.status_code == 200
    results = {r["slotId"]: r for r in response.json()["results"]}
    assert results["S1"]["outcome"] == "changed"
    assert results["S9"] == {"slotId": "S9", "outcome": "unknown_slot", "isOccupied": None}
    assert slot(client, "S1")["isOccupied"] is True


def test_device_key_is_required(client):
    seed(client)
    body = {"readings": [{"slotId": "S1", "distanceCm": 8.0}]}
    assert client.post("/devices/slot-readings", json=body).status_code == 401
    wrong = {"X-Device-Key": "wrong"}
    assert client.post("/devices/slot-readings", headers=wrong, json=body).status_code == 401
    assert slot(client, "S1")["isOccupied"] is False  # nothing changed


def test_invalid_requests_return_422(client):
    seed(client)
    assert client.post("/devices/slot-readings", headers=DEVICE, json={"readings": []}).status_code == 422
    assert report(client, [("S1", -1.0)]).status_code == 422  # negative distance
    assert report(client, [("S1", 501.0)]).status_code == 422  # beyond sensor range
    assert report(client, [("S1", 5.0), ("S1", 30.0)]).status_code == 422  # duplicate slot
    assert report(client, [("bad id", 5.0)]).status_code == 422
    too_many = [(f"S{number}", 5.0) for number in range(1, 22)]
    assert report(client, too_many).status_code == 422
    assert slot(client, "S1")["isOccupied"] is False


def test_four_slots_in_one_request(client):
    seed(client)
    response = report(client, [("S1", 8.0), ("S2", 40.0), ("S3", None), ("S4", 3.0)])
    results = {r["slotId"]: r for r in response.json()["results"]}
    assert results["S1"]["isOccupied"] is True
    assert results["S2"]["outcome"] == "unchanged"
    assert results["S3"]["outcome"] == "no_echo"
    assert results["S4"]["isOccupied"] is True


def test_sensor_state_steers_entry_and_shows_on_the_dashboard(client, monkeypatch):
    seed(client)
    report(client, [("S1", 6.0)])  # a car is physically in S1

    monkeypatch.setattr(
        "src.recognition.controller.call_plate_recognizer",
        lambda *args, **kwargs: {"results": [{"plate": "mh12ab1234", "score": 0.95}]},
    )
    entry = client.post("/sessions/entry", headers=DEVICE, files={"image": ("car.jpg", JPEG, "image/jpeg")})
    assert entry.json()["slotId"] == "S2"  # S1 is skipped

    slots = client.get("/dashboard/availability").json()["slots"]
    assert {s["slotId"]: s["state"] for s in slots}["S1"] == "occupied"


def test_a_disabled_slot_still_records_its_physical_state(client):
    seed(client)
    client.patch("/slots/S1", json={"isEnabled": False})
    response = report(client, [("S1", 8.0)])
    assert response.json()["results"][0]["outcome"] == "changed"
    assert slot(client, "S1")["isOccupied"] is True


def test_direct_is_occupied_flag_in_slot_readings(client):
    seed(client)
    # Direct boolean True
    body1 = {"readings": [{"slotId": "S1", "isOccupied": True}]}
    res1 = client.post("/devices/slot-readings", headers=DEVICE, json=body1)
    assert res1.status_code == 200
    assert res1.json()["results"] == [{"slotId": "S1", "outcome": "changed", "isOccupied": True}]
    assert slot(client, "S1")["isOccupied"] is True

    # Direct boolean False
    body2 = {"readings": [{"slotId": "S1", "isOccupied": False}]}
    res2 = client.post("/devices/slot-readings", headers=DEVICE, json=body2)
    assert res2.status_code == 200
    assert res2.json()["results"] == [{"slotId": "S1", "outcome": "changed", "isOccupied": False}]
    assert slot(client, "S1")["isOccupied"] is False


def test_direct_is_occupied_with_ultrasonic_distance(client):
    seed(client)
    # Both distanceCm and isOccupied supplied: isOccupied takes precedence
    body = {"readings": [{"slotId": "S1", "distanceCm": 8.4, "isOccupied": True}]}
    res = client.post("/devices/slot-readings", headers=DEVICE, json=body)
    assert res.status_code == 200
    assert res.json()["results"][0]["isOccupied"] is True
    assert slot(client, "S1")["isOccupied"] is True