import json

import pytest

from src import mqtt_client
from src.mqtt_client import MqttPublishError


class FakeInfo:
    def __init__(self, published):
        self._published = published

    def wait_for_publish(self, timeout=None):
        pass

    def is_published(self):
        return self._published


class FakeMqttClient:
    """Stands in for paho's Client so no real broker is needed."""

    instances = []
    connect_error = None
    confirms = True

    def __init__(self, *args, **kwargs):
        self.calls = []
        FakeMqttClient.instances.append(self)

    def username_pw_set(self, username, password=None):
        self.calls.append(("auth", username, password))

    def tls_set(self):
        self.calls.append(("tls",))

    def connect(self, host, port, keepalive=60):
        if FakeMqttClient.connect_error is not None:
            raise FakeMqttClient.connect_error
        self.calls.append(("connect", host, port))

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def publish(self, topic, payload, qos=0, retain=False):
        self.calls.append(("publish", topic, payload, qos, retain))
        return FakeInfo(FakeMqttClient.confirms)

    def disconnect(self):
        pass


@pytest.fixture
def fake_paho(monkeypatch):
    FakeMqttClient.instances = []
    FakeMqttClient.connect_error = None
    FakeMqttClient.confirms = True
    monkeypatch.setattr("src.mqtt_client.mqtt.Client", FakeMqttClient)
    monkeypatch.setattr("src.config.settings.mqtt_host", "broker.test")
    monkeypatch.setattr("src.config.settings.mqtt_port", 8883)
    monkeypatch.setattr("src.config.settings.mqtt_username", "user")
    monkeypatch.setattr("src.config.settings.mqtt_password", "pw")
    monkeypatch.setattr("src.config.settings.mqtt_use_tls", True)
    return FakeMqttClient


def test_publish_uses_auth_tls_qos1_and_is_not_retained(fake_paho):
    mqtt_client.publish_message("some/topic", "hello")
    calls = fake_paho.instances[0].calls
    assert ("auth", "user", "pw") in calls
    assert ("tls",) in calls
    assert ("connect", "broker.test", 8883) in calls
    assert ("publish", "some/topic", "hello", 1, False) in calls


def test_publish_fails_when_the_broker_is_not_configured(fake_paho, monkeypatch):
    monkeypatch.setattr("src.config.settings.mqtt_host", "")
    with pytest.raises(MqttPublishError):
        mqtt_client.publish_message("some/topic", "hello")


def test_connection_problem_becomes_a_publish_error(fake_paho):
    fake_paho.connect_error = OSError("broker unreachable")
    with pytest.raises(MqttPublishError):
        mqtt_client.publish_message("some/topic", "hello")


def test_unconfirmed_message_is_an_error(fake_paho):
    fake_paho.confirms = False
    with pytest.raises(MqttPublishError):
        mqtt_client.publish_message("some/topic", "hello")


def test_exit_gate_open_message_contents(monkeypatch):
    sent = []
    monkeypatch.setattr("src.mqtt_client.publish_message", lambda topic, payload: sent.append((topic, payload)))
    monkeypatch.setattr("src.config.settings.mqtt_exit_gate_topic", "test/gate/exit")

    mqtt_client.send_exit_gate_open("session-123")

    topic, payload = sent[0]
    assert topic == "test/gate/exit"
    message = json.loads(payload)
    assert message["command"] == "open"
    assert message["gate"] == "exit"
    assert message["sessionId"] == "session-123"
    assert "issuedAt" in message