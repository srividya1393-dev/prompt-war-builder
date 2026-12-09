"""Pytest fixtures for Disaster Relief Swarm."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import InMemoryRepository
from app.main import SwarmContainer, build_container, create_app
from app.models import HazardType, RiskLevel, WeatherCondition


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        GEMINI_API_KEY="",
        GEMINI_MODEL="gemini-2.0-flash",
        GOOGLE_MAPS_API_KEY="",
        USE_FIRESTORE=False,
        ENVIRONMENT="test",
    )


@pytest.fixture
async def seeded_container(test_settings: Settings, monkeypatch) -> SwarmContainer:
    repo = InMemoryRepository()
    await repo.seed_if_empty()
    container = build_container(settings=test_settings, repo=repo, transit_step_delay=0.01)

    # Mock Open-Meteo network call so tests run fast and deterministically offline
    async def fake_query_open_meteo(
        location_id: str,
        location_name: str,
        location_type: str,
        lat: float,
        lon: float,
        state: str = "",
        region: str = "",
        client=None,
    ) -> WeatherCondition:
        return WeatherCondition(
            location_id=location_id,
            location_name=location_name,
            location_type=location_type,
            state=state,
            region=region,
            lat=lat,
            lon=lon,
            temperature_c=29.0,
            precipitation_mm=0.2,
            wind_speed_kmh=10.0,
            weather_code=1,
            hazard_type=HazardType.CLEAR,
            risk_level=RiskLevel.LOW,
            radius_km=0.0,
            advisory="Clear corridor conditions.",
            source="mock-open-meteo",
        )

    monkeypatch.setattr(container.weather_service, "_query_open_meteo", fake_query_open_meteo)
    return container


@pytest.fixture
def client(test_settings: Settings, monkeypatch):
    async def fake_query_open_meteo(
        location_id: str,
        location_name: str,
        location_type: str,
        lat: float,
        lon: float,
        state: str = "",
        region: str = "",
        client=None,
    ) -> WeatherCondition:
        return WeatherCondition(
            location_id=location_id,
            location_name=location_name,
            location_type=location_type,
            state=state,
            region=region,
            lat=lat,
            lon=lon,
            temperature_c=29.0,
            precipitation_mm=0.2,
            wind_speed_kmh=10.0,
            weather_code=1,
            hazard_type=HazardType.CLEAR,
            risk_level=RiskLevel.LOW,
            radius_km=0.0,
            advisory="Clear corridor conditions.",
            source="mock-open-meteo",
        )

    repo = InMemoryRepository()
    container = build_container(settings=test_settings, repo=repo, transit_step_delay=0.01)
    monkeypatch.setattr(container.weather_service, "_query_open_meteo", fake_query_open_meteo)
    app = create_app(container=container)
    with TestClient(app) as test_client:
        yield test_client
