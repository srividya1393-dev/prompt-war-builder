"""WeatherAgent: monitors Open-Meteo conditions for relevant camps/warehouses and flags danger zones."""

from __future__ import annotations

from typing import List, Optional, Tuple

from app.database import DatabaseRepository
from app.message_bus import MessageBus
from app.models import DangerZone, ReliefCamp, RiskLevel, WeatherCondition
from app.weather_service import WeatherService


class WeatherAgent:
    """Monitors relevant camp and warehouse weather and flags flood/storm/rain danger zones."""

    name = "WeatherAgent"

    def __init__(
        self,
        repo: DatabaseRepository,
        weather_service: WeatherService,
        bus: MessageBus,
    ) -> None:
        self.repo = repo
        self.weather_service = weather_service
        self.bus = bus

    async def assess(
        self,
        target_camp: Optional[ReliefCamp] = None,
        region: Optional[str] = None,
        requester: str = "CommanderAgent",
    ) -> Tuple[List[WeatherCondition], List[DangerZone]]:
        """Fetch weather only for relevant camps & warehouses (never all 35 points at once)."""
        camps = await self.repo.list_camps()
        warehouses = await self.repo.list_warehouses()

        if target_camp is not None:
            selected_camps = [target_camp]
            selected_warehouses = [w for w in warehouses if w.region == target_camp.region]
            scope_label = f"{target_camp.name} ({target_camp.region})"
        elif region and region.lower() != "all":
            selected_camps = [c for c in camps if c.region.lower() == region.lower()]
            selected_warehouses = [w for w in warehouses if w.region.lower() == region.lower()]
            scope_label = f"{region} sector"
        else:
            # Pan-India overview: pick up to 1 camp + 1 warehouse per region (max ~10 points)
            seen_camp_regions: set[str] = set()
            selected_camps = []
            for c in camps:
                if c.region not in seen_camp_regions:
                    seen_camp_regions.add(c.region)
                    selected_camps.append(c)

            seen_wh_regions: set[str] = set()
            selected_warehouses = []
            for w in warehouses:
                if w.region not in seen_wh_regions:
                    seen_wh_regions.add(w.region)
                    selected_warehouses.append(w)
            scope_label = "Pan-India regional hubs"

        locations = [
            (c.id, c.name, "camp", c.lat, c.lon, c.state, c.region) for c in selected_camps
        ] + [
            (w.id, w.name, "warehouse", w.lat, w.lon, w.state, w.region) for w in selected_warehouses
        ]

        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="info",
            text=f"Scanning Open-Meteo telemetry for {len(locations)} relevant node(s) in {scope_label}...",
        )

        conditions, danger_zones = await self.weather_service.fetch_all_weather(locations)
        await self.repo.save_danger_zones(danger_zones)
        await self.bus.publish_event(
            "weather_update",
            {
                "conditions": [c.model_dump() for c in conditions],
                "danger_zones": [z.model_dump() for z in danger_zones],
            },
        )

        high_count = sum(1 for z in danger_zones if z.risk_level == RiskLevel.HIGH)
        med_count = sum(1 for z in danger_zones if z.risk_level == RiskLevel.MEDIUM)
        if danger_zones:
            zone_names = ", ".join(f"{z.name} [{z.risk_level.value.upper()}]" for z in danger_zones[:3])
            summary = (
                f"Flagged {len(danger_zones)} danger zone(s) "
                f"(High: {high_count}, Medium: {med_count}) -> {zone_names}."
            )
            level = "warning" if high_count == 0 else "alert"
        else:
            summary = f"Scanned {len(conditions)} relevant locations ({scope_label}): all corridors LOW risk."
            level = "success"

        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level=level,
            text=summary,
            metadata={"danger_zone_count": len(danger_zones), "locations_scanned": len(conditions)},
        )
        return conditions, danger_zones
