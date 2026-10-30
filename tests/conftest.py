import uuid

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import AlreadyExists

from main import app


class FakeSnapshot:
    def __init__(self, data):
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class FakeDocument:
    def __init__(self, store, doc_id=None):
        self.store = store
        self.id = doc_id or uuid.uuid4().hex

    def get(self, transaction=None):
        return FakeSnapshot(self.store.get(self.id))

    def create(self, data):
        if self.id in self.store:
            raise AlreadyExists("document already exists")
        self.store[self.id] = dict(data)

    def update(self, changes):
        self.store[self.id].update(changes)


class FakeQuery:
    def __init__(self, store, filters=None):
        self.store = store
        self.filters = filters or []

    def where(self, *, filter):
        return FakeQuery(self.store, self.filters + [filter])

    def stream(self, transaction=None):
        results = []
        for data in self.store.values():
            if all(self._matches(data, f) for f in self.filters):
                results.append(FakeSnapshot(data))
        return results

    @staticmethod
    def _matches(data, f):
        value = data.get(f.field_path)
        if f.op_string == "==":
            return value == f.value
        # Like Firestore, a missing or null field never matches a range filter.
        if value is None:
            return False
        if f.op_string == ">":
            return value > f.value
        if f.op_string == ">=":
            return value >= f.value
        raise NotImplementedError(f"fake query does not support {f.op_string}")


class FakeCollection(FakeQuery):
    def document(self, doc_id=None):
        return FakeDocument(self.store, doc_id)


class FakeTransaction:
    def create(self, ref, data):
        ref.create(data)

    def update(self, ref, changes):
        ref.update(changes)


class FakeDB:
    def __init__(self):
        self.collections = {}

    def collection(self, name):
        return FakeCollection(self.collections.setdefault(name, {}))

    def transaction(self):
        return FakeTransaction()


def fake_verify_id_token(token, **kwargs):
    """Tokens like 'token-alice' belong to user 'alice'. Anything else is invalid."""
    if token.startswith("token-"):
        return {"uid": token.removeprefix("token-")}
    raise ValueError("invalid token")


@pytest.fixture
def client(monkeypatch):
    fake_db = FakeDB()
    monkeypatch.setattr("src.slots.models.get_db", lambda: fake_db)
    monkeypatch.setattr("src.reservations.models.get_db", lambda: fake_db)
    monkeypatch.setattr("src.parking_sessions.models.get_db", lambda: fake_db)
    monkeypatch.setattr("src.recognition.models.get_db", lambda: fake_db)
    monkeypatch.setattr("src.payments.models.get_db", lambda: fake_db)
    # In tests, run "transactional" functions directly (no real Firestore).
    # This patches the shared Firestore module, so it covers every feature.
    monkeypatch.setattr("src.reservations.models.firestore.transactional", lambda f: f)
    monkeypatch.setattr("src.auth.init_firebase", lambda: None)
    monkeypatch.setattr("src.auth.auth.verify_id_token", fake_verify_id_token)

    # Pin settings so the developer's real .env values never affect tests.
    monkeypatch.setattr("src.config.settings.device_api_key", "test-device-key")
    monkeypatch.setattr("src.config.settings.plate_recognizer_token", "test-provider-token")
    monkeypatch.setattr("src.config.settings.plate_recognizer_regions", "in")
    monkeypatch.setattr("src.config.settings.min_plate_confidence", 0.8)
    monkeypatch.setattr("src.config.settings.parking_hourly_rate", 20)
    monkeypatch.setattr("src.config.settings.parking_currency", "INR")
    monkeypatch.setattr("src.config.settings.mqtt_exit_gate_topic", "test/gate/exit")

    monkeypatch.setattr("src.config.settings.admin_uids", "admin1")
    monkeypatch.setattr("src.config.settings.payment_code_minutes", 15)

    # Never talk to a real MQTT broker in tests: record messages instead.
    published = []
    monkeypatch.setattr(
        "src.mqtt_client.publish_message", lambda topic, payload: published.append((topic, payload))
    )

    test_client = TestClient(app)
    test_client.fake_db = fake_db  # lets tests look inside the fake database
    test_client.mqtt_messages = published  # list of (topic, payload) that would have been sent
    return test_client
