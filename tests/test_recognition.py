import httpx

from src.recognition.controller import ProviderError

DEVICE = {"X-Device-Key": "test-device-key"}
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 10
PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes" * 10


class FakeProviderResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def mock_provider(monkeypatch, response):
    """Make the provider call return `response` without any network request."""
    monkeypatch.setattr(
        "src.recognition.controller.call_plate_recognizer", lambda *args, **kwargs: response
    )


def upload(client, content=JPEG, filename="car.jpg", headers=DEVICE):
    return client.post("/recognition", headers=headers, files={"image": (filename, content, "image/jpeg")})


def test_recognized_plate_is_returned_and_saved(client, monkeypatch):
    mock_provider(monkeypatch, {"results": [{"plate": "mh12ab1234", "score": 0.95}]})
    response = upload(client)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "recognized"
    assert body["plate"] == "MH12AB1234"
    assert body["confidence"] == 0.95

    saved = client.get(f"/recognition/events/{body['eventId']}", headers=DEVICE)
    assert saved.status_code == 200
    assert saved.json()["plate"] == "MH12AB1234"


def test_best_candidate_is_chosen(client, monkeypatch):
    mock_provider(monkeypatch, {"results": [
        {"plate": "low111", "score": 0.6},
        {"plate": "mh12ab1234", "score": 0.97},
    ]})
    assert upload(client).json()["plate"] == "MH12AB1234"


def test_no_plate_found(client, monkeypatch):
    mock_provider(monkeypatch, {"results": []})
    response = upload(client)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "no_plate_found"
    assert body["plate"] is None
    assert body["confidence"] is None


def test_low_confidence_plate_is_not_trusted(client, monkeypatch):
    mock_provider(monkeypatch, {"results": [{"plate": "mh12ab1234", "score": 0.5}]})
    body = upload(client).json()
    assert body["status"] == "low_confidence"
    assert body["plate"] == "MH12AB1234"


def test_plate_text_that_is_not_plausible_is_low_confidence(client, monkeypatch):
    mock_provider(monkeypatch, {"results": [{"plate": "ab", "score": 0.99}]})
    assert upload(client).json()["status"] == "low_confidence"


def test_provider_failure_returns_502_and_saves_event(client, monkeypatch):
    def failing(*args, **kwargs):
        raise ProviderError("Plate recognition service is unreachable or timed out")

    monkeypatch.setattr("src.recognition.controller.call_plate_recognizer", failing)
    response = upload(client)
    assert response.status_code == 502
    events = list(client.fake_db.collections["recognitionEvents"].values())
    assert len(events) == 1
    assert events[0]["status"] == "provider_error"


def test_malformed_provider_response_returns_502(client, monkeypatch):
    mock_provider(monkeypatch, {"results": [{"score": 0.9}]})  # no "plate" field
    assert upload(client).status_code == 502


def test_missing_device_key_returns_401(client):
    response = client.post("/recognition", files={"image": ("car.jpg", JPEG, "image/jpeg")})
    assert response.status_code == 401


def test_invalid_images_return_400(client):
    assert upload(client, content=b"just some text").status_code == 400
    assert upload(client, content=b"").status_code == 400


def test_too_large_image_returns_413(client):
    assert upload(client, content=JPEG + b"0" * (3 * 1024 * 1024)).status_code == 413


def test_missing_file_returns_422(client):
    assert client.post("/recognition", headers=DEVICE).status_code == 422


def test_png_is_accepted(client, monkeypatch):
    mock_provider(monkeypatch, {"results": [{"plate": "mh12ab1234", "score": 0.9}]})
    assert upload(client, content=PNG, filename="car.png").status_code == 201


def test_unknown_event_returns_404(client):
    assert client.get("/recognition/events/does-not-exist", headers=DEVICE).status_code == 404


def test_missing_provider_token_returns_500(client, monkeypatch):
    monkeypatch.setattr("src.config.settings.plate_recognizer_token", "")
    assert upload(client).status_code == 500


def test_provider_request_is_built_correctly(client, monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeProviderResponse(201, {"results": [{"plate": "mh12ab1234", "score": 0.93}]})

    monkeypatch.setattr("src.recognition.controller.httpx.post", fake_post)
    response = upload(client)
    assert response.status_code == 201
    assert response.json()["status"] == "recognized"
    assert captured["url"].startswith("https://api.platerecognizer.com")
    assert captured["headers"]["Authorization"] == "Token test-provider-token"
    assert "upload" in captured["files"]
    assert captured["data"] == {"regions": ["in"]}


def test_provider_error_status_returns_502_without_leaking_token(client, monkeypatch):
    monkeypatch.setattr(
        "src.recognition.controller.httpx.post",
        lambda url, **kwargs: FakeProviderResponse(403, {"detail": "forbidden"}),
    )
    response = upload(client)
    assert response.status_code == 502
    assert "403" in response.json()["detail"]
    assert "test-provider-token" not in response.text


def test_provider_timeout_returns_502(client, monkeypatch):
    def timing_out(url, **kwargs):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr("src.recognition.controller.httpx.post", timing_out)
    assert upload(client).status_code == 502