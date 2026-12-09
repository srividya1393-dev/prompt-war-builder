"""Security, input sanitization, config secrecy, and database fallback tests."""

from __future__ import annotations

from app.config import Settings
from app.database import InMemoryRepository, create_repository


def test_security_headers_and_config_does_not_leak_gemini_key(client):
    res = client.get("/api/config")
    assert res.status_code == 200
    body = res.json()
    assert "gemini_api_key" not in body
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in res.headers


def test_input_validation_rejects_xss_and_invalid_quantities(client):
    xss_res = client.post(
        "/api/requests",
        json={
            "camp": "<script>alert(1)</script>",
            "items": {"food": 50},
            "priority": "high",
        },
    )
    assert xss_res.status_code == 422

    xss_notes = client.post(
        "/api/requests",
        json={
            "camp": "camp-musi",
            "items": {"food": 50},
            "priority": "high",
            "notes": "<img src=x onerror=alert(1)>",
        },
    )
    assert xss_notes.status_code == 422

    neg_qty = client.post(
        "/api/requests",
        json={
            "camp": "camp-musi",
            "items": {"food": -10},
            "priority": "high",
        },
    )
    assert neg_qty.status_code == 422

    bad_item = client.post(
        "/api/requests",
        json={
            "camp": "camp-musi",
            "items": {"gold_bars": 5},
            "priority": "high",
        },
    )
    assert bad_item.status_code == 422


def test_unknown_camp_returns_404(client):
    res = client.post(
        "/api/requests",
        json={
            "camp": "nonexistent-camp",
            "items": {"food": 20},
            "priority": "low",
        },
    )
    assert res.status_code == 404


def test_firestore_fallback_returns_in_memory_when_disabled():
    settings = Settings(USE_FIRESTORE=False, GOOGLE_CLOUD_PROJECT="")
    repo = create_repository(settings)
    assert isinstance(repo, InMemoryRepository)
    assert repo.backend_name == "in-memory"
