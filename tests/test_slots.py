def make_slot(client, slot_id="S1", label="Slot S1"):
    return client.post("/slots", json={"slotId": slot_id, "label": label})


def test_create_slot_success(client):
    response = make_slot(client)
    assert response.status_code == 201
    body = response.json()
    assert body["slotId"] == "S1"
    assert body["isOccupied"] is False
    assert body["isAvailable"] is True


def test_create_duplicate_slot_returns_409(client):
    make_slot(client)
    assert make_slot(client).status_code == 409


def test_create_slot_invalid_id_returns_422(client):
    response = client.post("/slots", json={"slotId": "bad id!", "label": "x"})
    assert response.status_code == 422


def test_get_slot_and_lowercase_id(client):
    make_slot(client)
    assert client.get("/slots/S1").status_code == 200
    assert client.get("/slots/s1").json()["slotId"] == "S1"


def test_get_missing_slot_returns_404(client):
    assert client.get("/slots/S99").status_code == 404


def test_list_slots_sorted(client):
    make_slot(client, "S2", "Slot S2")
    make_slot(client, "S1", "Slot S1")
    ids = [s["slotId"] for s in client.get("/slots").json()]
    assert ids == ["S1", "S2"]


def test_seed_creates_four_slots_and_is_repeatable(client):
    first = client.post("/slots/seed").json()
    assert first["created"] == ["S1", "S2", "S3", "S4"]
    second = client.post("/slots/seed").json()
    assert second["created"] == []
    assert len(client.get("/slots").json()) == 4


def test_update_label_and_disable_slot(client):
    make_slot(client)
    response = client.patch("/slots/S1", json={"label": "VIP", "isEnabled": False})
    assert response.status_code == 200
    body = response.json()
    assert body["label"] == "VIP"
    assert body["isAvailable"] is False


def test_update_with_empty_body_returns_400(client):
    make_slot(client)
    assert client.patch("/slots/S1", json={}).status_code == 400


def test_update_missing_slot_returns_404(client):
    assert client.patch("/slots/S99", json={"label": "x"}).status_code == 404


def test_occupancy_cannot_be_changed_through_update(client):
    make_slot(client)
    client.patch("/slots/S1", json={"isOccupied": True, "label": "A"})
    assert client.get("/slots/S1").json()["isOccupied"] is False


def test_update_slot_occupancy_direct_api(client):
    make_slot(client)
    # Set occupied to true
    res = client.patch("/slots/S1/occupancy", json={"isOccupied": True})
    assert res.status_code == 200
    body = res.json()
    assert body["isOccupied"] is True
    assert body["isAvailable"] is False

    # Set occupied back to false
    res2 = client.patch("/slots/S1/occupancy", json={"isOccupied": False})
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["isOccupied"] is False
    assert body2["isAvailable"] is True


def test_update_slot_occupancy_missing_slot_returns_404(client):
    assert client.patch("/slots/S99/occupancy", json={"isOccupied": True}).status_code == 404


def test_update_slot_occupancy_invalid_body_returns_422(client):
    make_slot(client)
    assert client.patch("/slots/S1/occupancy", json={}).status_code == 422
    assert client.patch("/slots/S1/occupancy", json={"isOccupied": "not-a-bool"}).status_code == 422