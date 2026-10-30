import base64
import json
from pathlib import Path

import firebase_admin
from firebase_admin import credentials, firestore
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from environment variables or the .env file."""

    app_name: str = "Smart Parking Backend"
    app_env: str = "development"
    debug: bool = False
    firebase_credentials_path: str = "serviceAccountKey.json"
    firebase_credentials_json: str = ""
    firebase_credentials_base64: str = ""

    # Secret shared with trusted devices/staff tools. Set it in .env.
    device_api_key: str = ""

    # Plate Recognizer Snapshot Cloud
    plate_recognizer_token: str = ""
    plate_recognizer_url: str = "https://api.platerecognizer.com/v1/plate-reader/"
    plate_recognizer_regions: str = "in"  # comma-separated; empty = no region hint
    min_plate_confidence: float = 0.8  # below this, a plate is "low_confidence"

    # Billing: whole currency units (no decimals), charged per started hour.
    # Must be at least 1, otherwise a bill could never be paid.
    parking_hourly_rate: int = Field(default=20, gt=0)
    parking_currency: str = "INR"

    # Admin dashboard users: comma-separated Firebase UIDs (empty = nobody is admin)
    admin_uids: str = ""

    # How long a 6-digit payment code stays valid after it is shown
    payment_code_minutes: int = Field(default=15, gt=0)

    # A slot counts as occupied when its ultrasonic sensor reads below this distance (cm)
    slot_occupied_distance_cm: float = Field(default=15.0, gt=0)

    # MQTT broker used to send commands to the gate ESP32
    mqtt_host: str = ""  # empty = MQTT not configured
    mqtt_port: int = 8883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_use_tls: bool = True
    mqtt_entry_gate_topic: str = "smartparking/gate/entry/command"
    mqtt_exit_gate_topic: str = "smartparking/gate/exit/command"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()

_db = None


def init_firebase() -> None:
    """Start the Firebase Admin SDK once.

    Supports:
    1. FIREBASE_CREDENTIALS_JSON env var (raw JSON string or base64 encoded) - ideal for Vercel/Cloud.
    2. FIREBASE_CREDENTIALS_BASE64 env var.
    3. Local serviceAccountKey.json file path - ideal for local dev.
    """
    if firebase_admin._apps:
        return

    cert = None
    if settings.firebase_credentials_json and settings.firebase_credentials_json.strip():
        raw = settings.firebase_credentials_json.strip()
        if raw.startswith("{"):
            try:
                cert = json.loads(raw)
            except Exception:
                pass
        else:
            try:
                decoded = base64.b64decode(raw).decode("utf-8")
                cert = json.loads(decoded)
            except Exception:
                pass

    if cert is None and settings.firebase_credentials_base64 and settings.firebase_credentials_base64.strip():
        try:
            decoded = base64.b64decode(settings.firebase_credentials_base64.strip()).decode("utf-8")
            cert = json.loads(decoded)
        except Exception:
            pass

    if cert is not None:
        cred = credentials.Certificate(cert)
        firebase_admin.initialize_app(cred)
        return

    key_path = Path(settings.firebase_credentials_path)
    if key_path.is_file():
        cred = credentials.Certificate(str(key_path))
        firebase_admin.initialize_app(cred)
        return

    raise FileNotFoundError(
        f"Firebase credentials not found. Provide FIREBASE_CREDENTIALS_JSON or FIREBASE_CREDENTIALS_BASE64 "
        f"environment variable, or put {settings.firebase_credentials_path} in the project root."
    )


def get_db():
    """Return the Firestore client, connecting on first use only."""
    global _db
    if _db is None:
        init_firebase()
        _db = firestore.client()
    return _db
