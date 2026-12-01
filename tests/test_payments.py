import json
from datetime import datetime, timedelta, timezone

from src.mqtt_client import MqttPublishError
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


def broker_down(monkeypatch):
    def failing(topic, payload):
        raise MqttPublishError("broker down")

    monkeypatch.setattr("src.mqtt_client.publish_message", failing)


def broker_up(client, monkeypatch):
    monkeypatch.setattr(
        "src.mqtt_client.publish_message",
        lambda topic, payload: client.mqtt_messages.append((topic, payload)),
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
    client.mqtt_messages.clear()  # forget the entry gate command; these tests count exit messages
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


def test_payment_marks_paid_completes_session_and_sends_gate_command(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    assert client.mqtt_messages == []  # billing alone never opens the gate

    response = pay(client, payment_id, 60)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "paid"
    assert body["method"] == "mock"
    assert body["paidBy"] == "alice"
    assert body["paidAt"] is not None
    assert body["openGate"] is True
    assert body["gateCommandSent"] is True
    assert body["sessionStatus"] == "completed"

    session = get_session(client, session_id)
    assert session["status"] == "completed"
    assert session["exitTime"] is not None
    assert session["paymentId"] == payment_id
    assert session["gateCommandSentAt"] is not None

    assert len(client.mqtt_messages) == 1
    topic, payload = client.mqtt_messages[0]
    assert topic == "test/gate/exit"
    message = json.loads(payload)
    assert message["command"] == "open"
    assert message["gate"] == "exit"
    assert message["sessionId"] == session_id


def test_repeated_payment_request_records_one_payment_and_sends_one_command(client, monkeypatch):
    park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    first = pay(client, payment_id, 60)
    second = pay(client, payment_id, 60)
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["paymentId"] == first.json()["paymentId"]
    assert second.json()["paidAt"] == first.json()["paidAt"]  # nothing was re-recorded
    assert second.json()["gateCommandSent"] is True
    assert len(client.fake_db.collections["payments"]) == 1
    assert len(client.mqtt_messages) == 1


def test_wrong_amount_changes_nothing_and_sends_nothing(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    assert pay(client, payment_id, 1).status_code == 409
    assert client.get(f"/payments/{payment_id}", headers=ALICE).json()["status"] == "pending"
    assert get_session(client, session_id)["status"] == "active"
    assert client.mqtt_messages == []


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


def test_exit_without_paying_never_completes_the_session_or_sends_a_command(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    assert leave(client).json()["openGate"] is False
    assert leave(client).json()["openGate"] is False
    assert get_session(client, session_id)["status"] == "active"
    assert client.mqtt_messages == []


def test_broker_down_keeps_the_payment_and_a_repeated_request_retries(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]

    broker_down(monkeypatch)
    response = pay(client, payment_id, 60)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "paid"  # the payment itself is kept
    assert body["sessionStatus"] == "completed"
    assert body["gateCommandSent"] is False
    assert body["openGate"] is False
    assert get_session(client, session_id)["gateCommandSentAt"] is None

    broker_up(client, monkeypatch)
    retry = pay(client, payment_id, 60)
    assert retry.status_code == 200
    assert retry.json()["gateCommandSent"] is True
    assert len(client.mqtt_messages) == 1


def test_broker_down_then_photographing_the_paid_vehicle_again_retries(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    broker_down(monkeypatch)
    pay(client, payment_id, 60)

    broker_up(client, monkeypatch)
    body = leave(client).json()
    assert body["openGate"] is True
    assert body["reason"] == "exit_allowed"
    assert body["sessionId"] == session_id
    assert len(client.mqtt_messages) == 1


def test_exit_while_broker_still_down_reports_gate_command_failed(client, monkeypatch):
    park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    broker_down(monkeypatch)
    pay(client, payment_id, 60)

    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "gate_command_failed"


def test_a_command_that_was_sent_is_never_sent_again(client, monkeypatch):
    park(client, monkeypatch, 150)
    pay(client, leave(client).json()["paymentId"], 60)
    assert len(client.mqtt_messages) == 1

    body = leave(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "no_active_session"
    assert len(client.mqtt_messages) == 1


def test_retry_window_expires(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    broker_down(monkeypatch)
    pay(client, payment_id, 60)
    broker_up(client, monkeypatch)

    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["exitTime"] = datetime.now(timezone.utc) - timedelta(minutes=30)

    assert leave(client).json()["reason"] == "no_active_session"
    assert pay(client, payment_id, 60).json()["gateCommandSent"] is False
    assert client.mqtt_messages == []


def test_bill_that_became_out_of_date_cannot_be_paid(client, monkeypatch):
    session_id = park(client, monkeypatch, 50)
    first = leave(client).json()
    assert first["amountDue"] == 20

    # The stay crossed into the second hour, so the fee is now 40.
    set_entry_minutes_ago(client, session_id, 70)
    assert pay(client, first["paymentId"], 20).status_code == 409
    assert client.get(f"/payments/{first['paymentId']}", headers=ALICE).json()["status"] == "pending"
    assert get_session(client, session_id)["status"] == "active"
    assert client.mqtt_messages == []

    # The exit gate refreshes the same bill, and the new amount can be paid.
    refreshed = leave(client).json()
    assert refreshed["paymentId"] == first["paymentId"]
    assert refreshed["amountDue"] == 40
    assert pay(client, refreshed["paymentId"], 40).status_code == 201
    assert len(client.mqtt_messages) == 1


def test_cannot_pay_for_a_session_that_is_no_longer_active(client, monkeypatch):
    session_id = park(client, monkeypatch, 150)
    payment_id = leave(client).json()["paymentId"]
    session_models.complete_session(session_id)
    assert pay(client, payment_id, 60).status_code == 409
    assert client.mqtt_messages == []


def test_list_payments_endpoint(client, monkeypatch):
    now = datetime.now(timezone.utc)
    client.fake_db.collections.setdefault("payments", {})["p1"] = {
        "paymentId": "p1",
        "sessionId": "s1",
        "vehicleNumber": "MH12AB1234",
        "slotId": "S1",
        "amount": 20,
        "currency": "INR",
        "hourlyRate": 20,
        "durationSeconds": 1800,
        "status": "paid",
        "paidBy": "alice",
        "paidAt": now,
        "createdAt": now,
        "updatedAt": now,
    }
    client.fake_db.collections.setdefault("payments", {})["p2"] = {
        "paymentId": "p2",
        "sessionId": "s2",
        "vehicleNumber": "MH14XY9999",
        "slotId": "S2",
        "amount": 40,
        "currency": "INR",
        "hourlyRate": 20,
        "durationSeconds": 3600,
        "status": "paid",
        "paidBy": "bob",
        "paidAt": now,
        "createdAt": now,
        "updatedAt": now,
    }

    client.fake_db.collections.setdefault("payments", {})["p3_pending"] = {
        "paymentId": "p3_pending",
        "sessionId": "s3",
        "vehicleNumber": "MH12ZZ0001",
        "slotId": "S3",
        "amount": 20,
        "currency": "INR",
        "hourlyRate": 20,
        "durationSeconds": 600,
        "status": "pending",
        "paidBy": None,
        "paidAt": None,
        "createdAt": now,
        "updatedAt": now,
    }

    # Unauthenticated requests are rejected
    assert client.get("/payments").status_code == 401

    # Alice sees only her own paid payment
    res_alice = client.get("/payments", headers=ALICE)
    assert res_alice.status_code == 200
    items_alice = res_alice.json()
    assert len(items_alice) == 1
    assert items_alice[0]["paymentId"] == "p1"

    # Admin sees all paid payments (pending bills excluded)
    res_admin = client.get("/payments", headers={"Authorization": "Bearer token-admin1"})
    assert res_admin.status_code == 200
    items_admin = res_admin.json()
    assert len(items_admin) == 2
    assert {item["paymentId"] for item in items_admin} == {"p1", "p2"}
