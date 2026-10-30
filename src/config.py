import base64
import json
import logging
import os

import firebase_admin
from firebase_admin import credentials, firestore
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("smart_parking")


class Settings(BaseSettings):
    """Application settings, loaded from environment variables or the .env file."""

    app_name: str = "Smart Parking Backend"
    app_env: str = "development"
    debug: bool = False
    firebase_credentials_path: str = "serviceAccountKey.json"
    firebase_credentials_json: str = ""  # Full JSON string or base64-encoded JSON for Vercel/cloud hosting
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
    """Start the Firebase Admin SDK once, using env JSON or the service-account key file."""
    if not firebase_admin._apps:
        # 1. Prefer inline JSON string in FIREBASE_CREDENTIALS_JSON env var (ideal for Vercel/cloud hosting)
        if settings.firebase_credentials_json:
            raw_val = settings.firebase_credentials_json.strip()
            # If wrapped in quotes, unwrap
            if (raw_val.startswith('"') and raw_val.endswith('"')) or (raw_val.startswith("'") and raw_val.endswith("'")):
                raw_val = raw_val[1:-1]
            try:
                cert_dict = json.loads(raw_val)
                cred = credentials.Certificate(cert_dict)
                firebase_admin.initialize_app(cred)
                logger.info("Firebase initialized using FIREBASE_CREDENTIALS_JSON environment variable")
                return
            except Exception:
                try:
                    # Attempt base64 decode if plain JSON parsing failed
                    decoded_bytes = base64.b64decode(raw_val)
                    cert_dict = json.loads(decoded_bytes.decode("utf-8"))
                    cred = credentials.Certificate(cert_dict)
                    firebase_admin.initialize_app(cred)
                    logger.info("Firebase initialized using base64 FIREBASE_CREDENTIALS_JSON environment variable")
                    return
                except Exception as b64_err:
                    logger.warning("Could not parse FIREBASE_CREDENTIALS_JSON: %s", b64_err)

        # 2. Check if credentials file exists on disk (standard local development)
        if os.path.exists(settings.firebase_credentials_path):
            cred = credentials.Certificate(settings.firebase_credentials_path)
            firebase_admin.initialize_app(cred)
            logger.info("Firebase initialized using credentials file: %s", settings.firebase_credentials_path)
            return

        # 3. Fallback to Google Cloud Application Default Credentials if running in GCP environment
        try:
            cred = credentials.ApplicationDefault()
            firebase_admin.initialize_app(cred)
            logger.info("Firebase initialized using Application Default Credentials")
            return
        except Exception:
            raise FileNotFoundError(
                f"Firebase service account not found: file '{settings.firebase_credentials_path}' does not exist, "
                "and FIREBASE_CREDENTIALS_JSON environment variable is not set."
            )


def get_db():
    """Return the Firestore client, connecting on first use only."""
    global _db
    if _db is None:
        init_firebase()
        _db = firestore.client()
    return _db
