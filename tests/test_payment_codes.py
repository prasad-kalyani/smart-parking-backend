import re
from datetime import datetime, timedelta, timezone

from src.payments import models as payment_models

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


def park(client, monkeypatch, minutes_ago=150):
    """Seed slots, let the car in, then pretend it entered `minutes_ago` minutes ago."""
    client.post("/slots/seed")
    mock_plate(monkeypatch)
    session_id = enter(client).json()["sessionId"]
    client.mqtt_messages.clear()  # forget the entry gate command
    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["entryTime"] = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return session_id


def lookup(client, code, headers=ALICE):
    return client.get(f"/payments/code/{code}", headers=headers)


def pending(client, headers=ADMIN):
    return client.get("/payments/pending", headers=headers)


def only_payment(client):
    """The single payment document in the fake database, as (id, document)."""
    payments = client.fake_db.collections["payments"]
    assert len(payments) == 1
    return next(iter(payments.items()))


def test_exit_creates_a_bill_with_a_six_digit_code_for_the_display(client, monkeypatch):
    park(client, monkeypatch)
    body = leave(client).json()
    assert body["reason"] == "payment_required"
    assert re.fullmatch(r"[0-9]{6}", body["paymentCode"])

    shown = pending(client).json()
    assert len(shown) == 1
    assert shown[0]["paymentCode"] == body["paymentCode"]
    assert shown[0]["vehicleNumber"] == "MH12AB1234"
    assert shown[0]["slotId"] == "S1"
    assert shown[0]["amount"] == 60


def test_repeated_exit_keeps_the_same_code_and_extends_its_life(client, monkeypatch):
    park(client, monkeypatch)
    first = leave(client).json()["paymentCode"]

    payment_id, payment = only_payment(client)
    soon = datetime.now(timezone.utc) + timedelta(minutes=1)
    client.fake_db.collections["payments"][payment_id]["codeExpiresAt"] = soon

    assert leave(client).json()["paymentCode"] == first
    extended = client.fake_db.collections["payments"][payment_id]["codeExpiresAt"]
    assert extended > datetime.now(timezone.utc) + timedelta(minutes=10)


def test_user_looks_up_the_bill_by_code_and_pays_it(client, monkeypatch):
    session_id = park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]

    response = lookup(client, code)
    assert response.status_code == 200
    bill = response.json()
    assert bill["vehicleNumber"] == "MH12AB1234"
    assert bill["slotId"] == "S1"
    assert bill["amount"] == 60
    assert bill["status"] == "pending"

    paid = client.post(
        f"/payments/{bill['paymentId']}/mock-pay", headers=ALICE, json={"amount": bill["amount"]}
    )
    assert paid.status_code == 201
    assert paid.json()["openGate"] is True
    assert client.get(f"/sessions/{session_id}", headers=DEVICE).json()["status"] == "completed"
    assert len(client.mqtt_messages) == 1

    # The code works only once: after payment it is gone everywhere.
    assert lookup(client, code).status_code == 404
    assert pending(client).json() == []


def test_code_lookup_requires_login(client, monkeypatch):
    park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]
    assert client.get(f"/payments/code/{code}").status_code == 401


def test_wrong_or_malformed_code(client, monkeypatch):
    park(client, monkeypatch)
    leave(client)
    assert lookup(client, "000000").status_code == 404
    assert lookup(client, "12ab").status_code == 422
    assert lookup(client, "1234567").status_code == 422


def test_expired_code_is_rejected_until_the_car_is_photographed_again(client, monkeypatch):
    park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]

    payment_id, _ = only_payment(client)
    client.fake_db.collections["payments"][payment_id]["codeExpiresAt"] = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    )
    assert lookup(client, code).status_code == 404
    assert pending(client).json() == []

    # The car is photographed at the gate again: the same code works again.
    assert leave(client).json()["paymentCode"] == code
    assert lookup(client, code).status_code == 200
    assert len(pending(client).json()) == 1


def test_five_wrong_codes_lock_the_user_out(client, monkeypatch):
    park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]

    for _ in range(5):
        assert lookup(client, "000000").status_code == 404
    # Even the correct code is refused while locked out.
    assert lookup(client, code).status_code == 429


def test_lockout_ends_after_the_window(client, monkeypatch):
    park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]
    for _ in range(5):
        lookup(client, "000000")
    assert lookup(client, code).status_code == 429

    attempts = client.fake_db.collections["paymentCodeAttempts"]
    attempts["alice"]["windowStart"] = datetime.now(timezone.utc) - timedelta(minutes=11)
    assert lookup(client, code).status_code == 200


def test_a_correct_code_resets_the_wrong_attempt_counter(client, monkeypatch):
    park(client, monkeypatch)
    code = leave(client).json()["paymentCode"]

    for _ in range(4):
        lookup(client, "000000")
    assert lookup(client, code).status_code == 200  # success resets the counter
    for _ in range(4):
        lookup(client, "000000")
    assert lookup(client, code).status_code == 200  # still not locked out


def test_pending_list_is_admin_only(client, monkeypatch):
    park(client, monkeypatch)
    leave(client)
    assert client.get("/payments/pending").status_code == 401
    assert pending(client, headers=ALICE).status_code == 403
    assert pending(client, headers=ADMIN).status_code == 200


def test_pending_list_shows_only_unpaid_unexpired_bills(client, monkeypatch):
    park(client, monkeypatch)
    leave(client)
    assert len(pending(client).json()) == 1

    payment_id, _ = only_payment(client)
    client.fake_db.collections["payments"][payment_id]["status"] = "paid"
    assert pending(client).json() == []


def test_generated_codes_avoid_codes_in_use(client, monkeypatch):
    # Put a pending bill using code 123456 in the fake database.
    client.fake_db.collection("payments").document("existing").create(
        {"paymentCode": "123456", "status": "pending"}
    )
    numbers = iter([123456, 654321])
    monkeypatch.setattr("src.payments.models.secrets.randbelow", lambda limit: next(numbers))
    assert payment_models.generate_unique_code() == "654321"