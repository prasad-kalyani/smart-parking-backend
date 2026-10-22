from datetime import datetime, timedelta, timezone

from src.parking_sessions import models as session_models
from src.payments.controller import calculate_fee

DEVICE = {"X-Device-Key": "test-device-key"}
ALICE = {"Authorization": "Bearer token-alice"}
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 10


def mock_plate(monkeypatch, plate="mh12ab1234", score=0.95):
    """Pretend Plate Recognizer saw this plate."""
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


def set_entry_minutes_ago(client, session_id, minutes):
    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["entryTime"] = datetime.now(timezone.utc) - timedelta(minutes=minutes)


def park(client, monkeypatch, minutes_ago):
    """Seed slots, let the car in, then pretend it entered `minutes_ago` minutes ago."""
    client.post("/slots/seed")
    mock_plate(monkeypatch)
    session_id = enter(client).json()["sessionId"]
    set_entry_minutes_ago(client, session_id, minutes_ago)
    return session_id


def pay(client, payment_id, amount, headers=ALICE):
    return client.post(f"/payments/{payment_id}/mock-pay", headers=headers, json={"amount": amount})


def get_session(client, session_id):
    return client.get(f"/sessions/{session_id}", headers=DEVICE).json()


def test_fee_is_charged_per_started_hour(client):
    assert calculate_fee(0) == 20  # minimum one hour
    assert calculate_fee(60) == 20
    assert calculate_fee(3600) == 20
    assert calculate_fee(3601) == 40
    assert calculate_fee(9000) == 60


def test_exit_creates_a_pending_bill(client, monkeypatch):
    park(client, monkeypatch, 150)
    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "payment_required"
    assert body["amountDue"] == 60
    assert body["currency"] == "INR"

    bill = client.get(f"/payments/{body['paymentId']}", headers=ALICE).json()
    assert bill["status"] == "pending"
    assert bill["amount"] == 60
    assert bill["vehicleNumber"] == "MH12AB1234"
    assert bill["hourlyRate"] == 20


def test_repeated_exit_attempts_reuse_the_same_pending_bill(client, monkeypatch):
    park(client, monkeypatch, 150)
    first = leave(client).json()["paymentId"]
    second = leave(client).json()["paymentId"]
    assert first == second
    assert len(client.fake_db.collections["payments"]) == 1


def test_mock_payment_marks_paid_completes_session_and_returns_open_gate(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]

    response = pay(client, payment_id, 60)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "paid"
    assert body["method"] == "mock"
    assert body["paidBy"] == "alice"
    assert body["paidAt"] is not None
    assert body["openGate"] is True
    assert body["sessionStatus"] == "completed"

    # The database changed too: payment paid, session completed.
    assert client.get(f"/payments/{payment_id}", headers=ALICE).json()["status"] == "paid"
    session = get_session(client, session_id)
    assert session["status"] == "completed"
    assert session["exitTime"] is not None


def test_repeated_payment_request_records_only_one_payment(client, monkeypatch):
    park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    first = pay(client, payment_id, 60)
    second = pay(client, payment_id, 60)
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["paymentId"] == first.json()["paymentId"]
    assert second.json()["paidAt"] == first.json()["paidAt"]  # nothing was re-recorded
    assert second.json()["openGate"] is True
    assert len(client.fake_db.collections["payments"]) == 1


def test_wrong_amount_is_rejected_and_nothing_changes(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    assert pay(client, payment_id, 1).status_code == 409
    assert client.get(f"/payments/{payment_id}", headers=ALICE).json()["status"] == "pending"
    assert get_session(client, session_id)["status"] == "active"


def test_payment_endpoints_require_login(client):
    assert client.get("/payments/anything").status_code == 401
    assert client.post("/payments/anything/mock-pay", json={"amount": 1}).status_code == 401


def test_unknown_payment_returns_404(client):
    assert client.get("/payments/does-not-exist", headers=ALICE).status_code == 404
    assert pay(client, "does-not-exist", 20).status_code == 404


def test_invalid_amounts_return_422(client):
    assert pay(client, "anything", 0).status_code == 422
    response = client.post("/payments/anything/mock-pay", headers=ALICE, json={})
    assert response.status_code == 422


def test_exit_without_paying_never_completes_the_session(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    assert leave(client).json()["openGate"] is False
    assert leave(client).json()["openGate"] is False
    assert get_session(client, session_id)["status"] == "active"


def test_vehicle_that_paid_is_let_through_the_exit_gate_once(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    assert pay(client, payment_id, 60).status_code == 201

    body = leave(client).json()
    assert body["openGate"] is True
    assert body["reason"] == "exit_allowed"
    assert body["sessionId"] == session_id
    assert body["exitTime"] is not None
    assert get_session(client, session_id)["exitGateOpenedAt"] is not None

    # The same payment cannot open the gate a second time.
    again = leave(client).json()
    assert again["openGate"] is False
    assert again["reason"] == "no_active_session"


def test_paid_exit_window_expires(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    pay(client, leave(client).json()["paymentId"], 60)
    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["exitTime"] = datetime.now(timezone.utc) - timedelta(minutes=30)

    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "no_active_session"


def test_bill_that_became_out_of_date_cannot_be_paid(client, monkeypatch):
    session_id = park(client, monkeypatch, 50)
    first = leave(client).json()
    assert first["amountDue"] == 20

    # The stay crossed into the second hour, so the fee is now 40.
    set_entry_minutes_ago(client, session_id, 70)
    assert pay(client, first["paymentId"], 20).status_code == 409
    assert client.get(f"/payments/{first['paymentId']}", headers=ALICE).json()["status"] == "pending"
    assert get_session(client, session_id)["status"] == "active"

    # The exit gate refreshes the same bill, and the new amount can be paid.
    refreshed = leave(client).json()
    assert refreshed["paymentId"] == first["paymentId"]
    assert refreshed["amountDue"] == 40
    assert pay(client, refreshed["paymentId"], 40).status_code == 201


def test_cannot_pay_for_a_session_that_is_no_longer_active(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    session_models.complete_session(session_id)
    assert pay(client, payment_id, 60).status_code == 409