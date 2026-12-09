"""Open-Meteo weather client with 10-minute TTL caching and danger zone classification."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import httpx

from app.models import DangerZone, HazardType, RiskLevel, WeatherCondition

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


def classify_weather_risk(
    precipitation_mm: float,
    wind_speed_kmh: float,
    weather_code: int,
) -> Tuple[HazardType, RiskLevel, float, str]:
    """Classify Open-Meteo telemetry into hazard type, risk level, and danger radius."""
    if precipitation_mm >= 18.0 or weather_code in {65, 82, 96, 99}:
        return (
            HazardType.FLOOD,
            RiskLevel.HIGH,
            24.0,
            f"Flash-flood warning: {precipitation_mm:.1f} mm/h rainfall & {wind_speed_kmh:.0f} km/h winds.",
        )
    if wind_speed_kmh >= 45.0 or weather_code in {95}:
        return (
            HazardType.STORM,
            RiskLevel.HIGH,
            26.0,
            f"Severe storm cell: gusts {wind_speed_kmh:.0f} km/h.",
        )
    if precipitation_mm >= 6.0 or wind_speed_kmh >= 28.0 or weather_code in {61, 63, 80, 81}:
        hazard = HazardType.STORM if wind_speed_kmh >= 28.0 else HazardType.HEAVY_RAIN
        return (
            hazard,
            RiskLevel.MEDIUM,
            18.0,
            f"Moderate hazard ({hazard.value}): {precipitation_mm:.1f} mm/h rain, {wind_speed_kmh:.0f} km/h wind.",
        )
    return (
        HazardType.CLEAR,
        RiskLevel.LOW,
        0.0,
        "Clear corridor conditions.",
    )


class WeatherService:
    """Fetches weather from Open-Meteo in parallel and caches results for 10 minutes."""

    def __init__(self, cache_ttl_seconds: int = 600) -> None:
        self._ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, WeatherCondition]] = {}
        self._simulated_zones: List[DangerZone] = []
        self._lock = asyncio.Lock()

    async def set_simulated_danger_zones(self, zones: List[DangerZone]) -> None:
        async with self._lock:
            self._simulated_zones = list(zones)

    async def get_simulated_danger_zones(self) -> List[DangerZone]:
        async with self._lock:
            return list(self._simulated_zones)

    async def clear_cache(self) -> None:
        async with self._lock:
            self._cache.clear()

    async def fetch_location_weather(
        self,
        location_id: str,
        location_name: str,
        location_type: str,
        lat: float,
        lon: float,
        state: str = "",
        region: str = "",
        client: Optional[httpx.AsyncClient] = None,
    ) -> WeatherCondition:
        """Fetch weather for one point using 10-minute cache."""
        now = time.monotonic()
        async with self._lock:
            cached = self._cache.get(location_id)
            if cached and (now - cached[0]) < self._ttl:
                return cached[1]

        condition = await self._query_open_meteo(
            location_id=location_id,
            location_name=location_name,
            location_type=location_type,
            lat=lat,
            lon=lon,
            state=state,
            region=region,
            client=client,
        )
        async with self._lock:
            self._cache[location_id] = (time.monotonic(), condition)
        return condition

    async def _query_open_meteo(
        self,
        location_id: str,
        location_name: str,
        location_type: str,
        lat: float,
        lon: float,
        state: str = "",
        region: str = "",
        client: Optional[httpx.AsyncClient] = None,
    ) -> WeatherCondition:
        params = {
            "latitude": round(lat, 4),
            "longitude": round(lon, 4),
            "current": "temperature_2m,precipitation,wind_speed_10m,weather_code",
            "timezone": "Asia/Kolkata",
        }
        try:
            if client is not None:
                resp = await client.get(OPEN_METEO_URL, params=params, timeout=6.0)
            else:
                async with httpx.AsyncClient(timeout=6.0) as local_client:
                    resp = await local_client.get(OPEN_METEO_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
            current = payload.get("current", {})
            temp = float(current.get("temperature_2m", 29.5))
            precip = float(current.get("precipitation", 0.0))
            wind = float(current.get("wind_speed_10m", 12.0))
            code = int(current.get("weather_code", 0))
            source = "open-meteo"
        except Exception as exc:
            logger.warning("Open-Meteo unavailable for %s (%s); using baseline fallback.", location_id, exc)
            temp = 29.0
            precip = 0.4
            wind = 11.5
            code = 2
            source = "open-meteo-fallback"

        hazard, risk, radius_km, advisory = classify_weather_risk(precip, wind, code)
        return WeatherCondition(
            location_id=location_id,
            location_name=location_name,
            location_type=location_type,
            state=state,
            region=region,
            lat=lat,
            lon=lon,
            temperature_c=round(temp, 1),
            precipitation_mm=round(precip, 1),
            wind_speed_kmh=round(wind, 1),
            weather_code=code,
            hazard_type=hazard,
            risk_level=risk,
            radius_km=radius_km,
            advisory=advisory,
            source=source,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    async def fetch_all_weather(
        self,
        locations: List[Tuple[str, str, str, float, float, str, str]],
    ) -> Tuple[List[WeatherCondition], List[DangerZone]]:
        """Fetch weather concurrently via asyncio.gather and derive danger zones."""
        async with httpx.AsyncClient(timeout=6.0) as client:
            tasks = [
                self.fetch_location_weather(
                    location_id=loc_id,
                    location_name=name,
                    location_type=loc_type,
                    lat=lat,
                    lon=lon,
                    state=state,
                    region=region,
                    client=client,
                )
                for loc_id, name, loc_type, lat, lon, state, region in locations
            ]
            conditions = await asyncio.gather(*tasks)

        zones: List[DangerZone] = []
        for cond in conditions:
            if cond.risk_level in (RiskLevel.MEDIUM, RiskLevel.HIGH):
                zones.append(
                    DangerZone(
                        id=f"dz-{cond.location_id}",
                        name=f"{cond.location_name} {cond.hazard_type.value.replace('_', ' ').title()}",
                        state=cond.state,
                        region=cond.region,
                        lat=cond.lat,
                        lon=cond.lon,
                        radius_km=max(15.0, cond.radius_km),
                        hazard_type=cond.hazard_type,
                        risk_level=cond.risk_level,
                        precipitation_mm=cond.precipitation_mm,
                        wind_speed_kmh=cond.wind_speed_kmh,
                        advisory=cond.advisory,
                    )
                )

        async with self._lock:
            sim_zones = list(self._simulated_zones)
        zones.extend(sim_zones)

        return list(conditions), zones
