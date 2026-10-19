from datetime import datetime, timedelta, timezone

ALICE = {"Authorization": "Bearer token-alice"}
BOB = {"Authorization": "Bearer token-bob"}


def hours_from_now(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def seed(client):
    client.post("/slots/seed")


def book(client, start, end, headers=ALICE, slot="S1"):
    return client.post(
        "/reservations",
        headers=headers,
        json={"slotId": slot, "startTime": start, "endTime": end},
    )


def test_create_reservation_success(client):
    seed(client)
    response = book(client, hours_from_now(2), hours_from_now(3))
    assert response.status_code == 201
    body = response.json()
    assert body["userId"] == "alice"
    assert body["slotId"] == "S1"
    assert body["status"] == "active"
    assert body["reservationId"]


def test_user_id_in_body_is_ignored(client):
    seed(client)
    response = client.post(
        "/reservations",
        headers=ALICE,
        json={"slotId": "S1", "userId": "bob",
              "startTime": hours_from_now(2), "endTime": hours_from_now(3)},
    )
    assert response.json()["userId"] == "alice"


def test_missing_token_returns_401(client):
    response = client.get("/reservations")
    assert response.status_code == 401


def test_invalid_token_returns_401(client):
    response = client.get("/reservations", headers={"Authorization": "Bearer garbage"})
    assert response.status_code == 401


def test_end_before_start_returns_422(client):
    seed(client)
    assert book(client, hours_from_now(3), hours_from_now(2)).status_code == 422


def test_time_without_timezone_returns_422(client):
    seed(client)
    response = book(client, "2030-01-01T10:00:00", "2030-01-01T11:00:00")
    assert response.status_code == 422


def test_start_in_past_returns_400(client):
    seed(client)
    assert book(client, hours_from_now(-2), hours_from_now(-1)).status_code == 400


def test_too_long_reservation_returns_400(client):
    seed(client)
    assert book(client, hours_from_now(2), hours_from_now(27)).status_code == 400


def test_missing_slot_returns_404(client):
    assert book(client, hours_from_now(2), hours_from_now(3), slot="S9").status_code == 404


def test_disabled_slot_returns_400(client):
    seed(client)
    client.patch("/slots/S1", json={"isEnabled": False})
    assert book(client, hours_from_now(2), hours_from_now(3)).status_code == 400


def test_overlapping_reservation_returns_409(client):
    seed(client)
    assert book(client, hours_from_now(2), hours_from_now(4)).status_code == 201
    assert book(client, hours_from_now(3), hours_from_now(5), headers=BOB).status_code == 409


def test_back_to_back_and_other_slot_are_allowed(client):
    seed(client)
    t1, t2, t3 = hours_from_now(2), hours_from_now(3), hours_from_now(4)
    assert book(client, t1, t2).status_code == 201
    assert book(client, t2, t3, headers=BOB).status_code == 201  # starts when the first ends
    assert book(client, t1, t2, headers=BOB, slot="S2").status_code == 201  # different slot


def test_list_returns_only_own_reservations(client):
    seed(client)
    book(client, hours_from_now(2), hours_from_now(3), headers=ALICE, slot="S1")
    book(client, hours_from_now(2), hours_from_now(3), headers=BOB, slot="S2")
    reservations = client.get("/reservations", headers=ALICE).json()
    assert len(reservations) == 1
    assert reservations[0]["slotId"] == "S1"


def test_get_own_reservation_but_not_others(client):
    seed(client)
    reservation_id = book(client, hours_from_now(2), hours_from_now(3)).json()["reservationId"]
    assert client.get(f"/reservations/{reservation_id}", headers=ALICE).status_code == 200
    assert client.get(f"/reservations/{reservation_id}", headers=BOB).status_code == 404
    assert client.get("/reservations/does-not-exist", headers=ALICE).status_code == 404


def test_cancel_reservation(client):
    seed(client)
    reservation_id = book(client, hours_from_now(2), hours_from_now(3)).json()["reservationId"]

    # Bob cannot cancel Alice's reservation
    assert client.post(f"/reservations/{reservation_id}/cancel", headers=BOB).status_code == 404

    response = client.post(f"/reservations/{reservation_id}/cancel", headers=ALICE)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["cancelledAt"] is not None

    # Cancelling twice is a conflict
    assert client.post(f"/reservations/{reservation_id}/cancel", headers=ALICE).status_code == 409


def test_cancelled_reservation_frees_the_slot(client):
    seed(client)
    t1, t2 = hours_from_now(2), hours_from_now(3)
    reservation_id = book(client, t1, t2).json()["reservationId"]
    client.post(f"/reservations/{reservation_id}/cancel", headers=ALICE)
    assert book(client, t1, t2, headers=BOB).status_code == 201