import json
from datetime import datetime, timedelta, timezone

from src import mqtt_client
from src.config import settings
from src.mqtt_client import MqttPublishError

DEVICE = {"X-Device-Key": "test-device-key"}
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 10


def mock_plate(monkeypatch, plate="mh12ab1234", score=0.95):
    """Pretend Plate Recognizer saw this plate (or nothing, if plate is None)."""
    response = {"results": [{"plate": plate, "score": score}] if plate else []}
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


def enter(client):
    return client.post("/sessions/entry", headers=DEVICE, files={"image": ("car.jpg", JPEG, "image/jpeg")})


def seed(client):
    client.post("/slots/seed")


def get_session(client, session_id):
    return client.get(f"/sessions/{session_id}", headers=DEVICE).json()


def test_entry_sends_open_command_after_the_session_is_stored(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    body = enter(client).json()
    assert body["openGate"] is True
    assert body["reason"] == "entry_allowed"

    session = get_session(client, body["sessionId"])
    assert session["status"] == "active"
    assert session["vehicleNumber"] == "MH12AB1234"
    assert session["entryGateCommandSentAt"] is not None

    assert len(client.mqtt_messages) == 1
    topic, payload = client.mqtt_messages[0]
    assert topic == settings.mqtt_entry_gate_topic
    message = json.loads(payload)
    assert message["command"] == "open"
    assert message["gate"] == "entry"
    assert message["sessionId"] == body["sessionId"]


def test_denied_entries_send_nothing(client, monkeypatch):
    seed(client)

    mock_plate(monkeypatch, None)  # nothing recognized
    assert enter(client).json()["reason"] == "plate_not_recognized"
    assert client.mqtt_messages == []

    mock_plate(monkeypatch)  # first entry works: one command
    assert enter(client).json()["openGate"] is True
    assert len(client.mqtt_messages) == 1

    second = enter(client).json()  # same vehicle again: command already sent
    assert second["openGate"] is False
    assert second["reason"] == "vehicle_already_inside"
    assert len(client.mqtt_messages) == 1


def test_no_slot_available_sends_nothing(client, monkeypatch):
    seed(client)
    for number in range(4):
        mock_plate(monkeypatch, f"MH01AA000{number}")
        assert enter(client).json()["openGate"] is True
    assert len(client.mqtt_messages) == 4

    mock_plate(monkeypatch, "MH01AA0009")
    body = enter(client).json()
    assert body["reason"] == "no_slot_available"
    assert len(client.mqtt_messages) == 4


def test_broker_down_keeps_the_session_but_does_not_open_the_gate(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    broker_down(monkeypatch)

    body = enter(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "gate_command_failed"
    assert body["sessionId"] is not None

    session = get_session(client, body["sessionId"])
    assert session["status"] == "active"  # the data is stored
    assert session["entryGateCommandSentAt"] is None  # but the gate was not told to open
    assert client.mqtt_messages == []


def test_photographing_again_retries_the_command_without_a_second_session(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    broker_down(monkeypatch)
    first = enter(client).json()

    broker_up(client, monkeypatch)
    retry = enter(client).json()
    assert retry["openGate"] is True
    assert retry["reason"] == "entry_allowed"
    assert retry["sessionId"] == first["sessionId"]  # same session, none created
    assert len(client.mqtt_messages) == 1
    assert len(client.get("/sessions", headers=DEVICE).json()) == 1
    assert get_session(client, first["sessionId"])["entryGateCommandSentAt"] is not None

    # Now that the command went out, another photo does not send it again.
    third = enter(client).json()
    assert third["reason"] == "vehicle_already_inside"
    assert len(client.mqtt_messages) == 1


def test_retry_window_expires(client, monkeypatch):
    seed(client)
    mock_plate(monkeypatch)
    broker_down(monkeypatch)
    session_id = enter(client).json()["sessionId"]

    broker_up(client, monkeypatch)
    sessions = client.fake_db.collections["parkingSessions"]
    sessions[session_id]["entryTime"] = datetime.now(timezone.utc) - timedelta(minutes=30)

    body = enter(client).json()
    assert body["openGate"] is False
    assert body["reason"] == "vehicle_already_inside"
    assert client.mqtt_messages == []


def test_entry_gate_open_message_contents(monkeypatch):
    sent = []
    monkeypatch.setattr("src.mqtt_client.publish_message", lambda topic, payload: sent.append((topic, payload)))

    mqtt_client.send_entry_gate_open("session-123")

    topic, payload = sent[0]
    assert topic == settings.mqtt_entry_gate_topic
    message = json.loads(payload)
    assert message["command"] == "open"
    assert message["gate"] == "entry"
    assert message["sessionId"] == "session-123"
    assert "issuedAt" in message