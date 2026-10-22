import json
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from src.config import settings

PUBLISH_TIMEOUT_SECONDS = 5


class MqttPublishError(Exception):
    """The message could not be handed to the MQTT broker."""


def publish_message(topic: str, payload: str) -> None:
    """Connect to the broker, publish ONE message (QoS 1), then disconnect.

    A short-lived connection per command is plenty for rare gate commands and
    avoids keeping background threads alive. Raises MqttPublishError on failure.
    """
    if not settings.mqtt_host:
        raise MqttPublishError("MQTT broker is not configured")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if settings.mqtt_username:
        client.username_pw_set(settings.mqtt_username, settings.mqtt_password)
    if settings.mqtt_use_tls:
        client.tls_set()  # verifies the broker's certificate with the system CA list

    try:
        client.connect(settings.mqtt_host, settings.mqtt_port, keepalive=10)
        client.loop_start()
        # retain=False: a retained "open" would re-open the gate whenever the ESP32 reconnects.
        info = client.publish(topic, payload, qos=1, retain=False)
        info.wait_for_publish(timeout=PUBLISH_TIMEOUT_SECONDS)
        if not info.is_published():
            raise MqttPublishError("MQTT broker did not confirm the message in time")
    except (OSError, ValueError, RuntimeError) as error:
        raise MqttPublishError("Could not publish to the MQTT broker") from error
    finally:
        client.loop_stop()
        client.disconnect()


def _send_gate_open(topic: str, gate: str, session_id: str) -> None:
    message = {
        "command": "open",
        "gate": gate,
        "sessionId": session_id,
        "issuedAt": datetime.now(timezone.utc).isoformat(),
    }
    publish_message(topic, json.dumps(message))


def send_entry_gate_open(session_id: str) -> None:
    """Tell the entry-gate ESP32 to open. Raises MqttPublishError if it cannot be sent."""
    _send_gate_open(settings.mqtt_entry_gate_topic, "entry", session_id)


def send_exit_gate_open(session_id: str) -> None:
    """Tell the exit-gate ESP32 to open. Raises MqttPublishError if it cannot be sent."""
    _send_gate_open(settings.mqtt_exit_gate_topic, "exit", session_id)