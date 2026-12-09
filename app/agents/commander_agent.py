"""CommanderAgent: pan-India orchestrator coordinating the 5 specialist agents."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional

from app.agents.base import run_adk_reasoning
from app.agents.dispatch_agent import DispatchAgent
from app.agents.fleet_agent import FleetAgent, NoAvailableVehicleError
from app.agents.inventory_agent import InventoryAgent
from app.agents.route_agent import RouteAgent
from app.agents.weather_agent import WeatherAgent
from app.config import Settings
from app.database import DatabaseRepository
from app.message_bus import MessageBus
from app.models import (
    DangerZone,
    EmergencyLevel,
    HazardType,
    PriorityLevel,
    ReliefCamp,
    ReliefOrder,
    ReliefRequestInput,
    RiskLevel,
    SituationType,
)
from app.agents.village_assessment_agent import VillageAssessmentAgent


class CampNotFoundError(Exception):
    """Raised when the requested relief camp does not exist."""


@dataclass(frozen=True)
class DisasterScenario:
    name: str
    region: str
    state: str
    hazard_type: HazardType
    center_lat: float
    center_lon: float
    radius_km: float
    advisory: str


INDIAN_DISASTER_SCENARIOS: List[DisasterScenario] = [
    DisasterScenario(
        name="Assam Brahmaputra Monsoon Flood",
        region="North-East",
        state="Assam",
        hazard_type=HazardType.FLOOD,
        center_lat=26.38,
        center_lon=92.45,
        radius_km=65.0,
        advisory="Brahmaputra embankment breach; NH-37 waterlogged.",
    ),
    DisasterScenario(
        name="Odisha Bay of Bengal Cyclone",
        region="East",
        state="Odisha",
        hazard_type=HazardType.STORM,
        center_lat=20.08,
        center_lon=86.15,
        radius_km=75.0,
        advisory="Severe cyclonic storm surge along Puri-Balasore coast.",
    ),
    DisasterScenario(
        name="Bihar Kosi River Flash Flood",
        region="East",
        state="Bihar",
        hazard_type=HazardType.FLOOD,
        center_lat=25.92,
        center_lon=85.58,
        radius_km=60.0,
        advisory="Kosi basin overflow submerging northern Bihar feeder roads.",
    ),
    DisasterScenario(
        name="Kerala Malabar Heavy Flood",
        region="South",
        state="Kerala",
        hazard_type=HazardType.FLOOD,
        center_lat=10.62,
        center_lon=76.25,
        radius_km=55.0,
        advisory="High-intensity monsoon flooding across Kerala districts.",
    ),
    DisasterScenario(
        name="Chennai Coastal Heavy Rain",
        region="South",
        state="Tamil Nadu",
        hazard_type=HazardType.HEAVY_RAIN,
        center_lat=13.02,
        center_lon=80.22,
        radius_km=45.0,
        advisory="Urban inundation across southern Chennai corridors.",
    ),
    DisasterScenario(
        name="Uttarakhand Himalayan Landslide",
        region="North",
        state="Uttarakhand",
        hazard_type=HazardType.STORM,
        center_lat=30.44,
        center_lon=78.85,
        radius_km=55.0,
        advisory="Cloudburst and hillside landslide blocking mountain highways.",
    ),
    DisasterScenario(
        name="Mumbai Konkan Extreme Rain",
        region="West",
        state="Maharashtra",
        hazard_type=HazardType.HEAVY_RAIN,
        center_lat=18.78,
        center_lon=73.12,
        radius_km=50.0,
        advisory="Extreme Konkan rainfall causing Mithi & coastal arterial flooding.",
    ),
]


class CommanderAgent:
    """Orchestrates Weather -> Inventory -> Fleet -> Route -> Dispatch for each relief request."""

    name = "CommanderAgent"

    def __init__(
        self,
        settings: Settings,
        repo: DatabaseRepository,
        bus: MessageBus,
        weather_agent: WeatherAgent,
        inventory_agent: InventoryAgent,
        fleet_agent: FleetAgent,
        route_agent: RouteAgent,
        dispatch_agent: DispatchAgent,
        village_agent: Optional[VillageAssessmentAgent] = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.bus = bus
        self.weather_agent = weather_agent
        self.inventory_agent = inventory_agent
        self.fleet_agent = fleet_agent
        self.route_agent = route_agent
        self.dispatch_agent = dispatch_agent
        self.village_agent = village_agent

    async def handle_request(
        self,
        request: ReliefRequestInput,
        run_background_transit: bool = True,
    ) -> ReliefOrder:
        """Decompose a relief request and coordinate all specialist agents in order."""
        camp = await self.repo.get_camp(request.camp)
        if camp is None:
            raise CampNotFoundError(f"Relief camp '{request.camp}' not found.")

        items = request.item_quantities()
        total_units = sum(items.values())
        emergency_level = request.emergency_level
        village_assessment = None
        if self.village_agent and request.village:
            village = self.village_agent.get_village(request.village)
            if village:
                village_assessment = await self.village_agent.assess(
                    village, request.situation_type.value if request.situation_type else "flood",
                    emergency_level, request.people_affected or None, request.injured_count,
                )

        await self.bus.publish_agent_message(
            agent=self.name,
            target="Swarm",
            level="info",
            text=(
                f"Mission received: {camp.name} ({camp.state}, {camp.region}) requests {items} "
                f"(total {total_units} units, priority={request.priority.value.upper()})."
            ),
        )

        # Stage 1: WeatherAgent (relevant camp + regional warehouses only)
        await self.bus.publish_agent_message(
            agent=self.name,
            target=self.weather_agent.name,
            level="info",
            text=f"Task 1/5: Assess weather & danger zones for {camp.name} ({camp.region}).",
        )
        _, danger_zones = await self.weather_agent.assess(target_camp=camp, requester=self.name)

        # Stage 2: InventoryAgent (same region first, then neighbor within MAX_DELIVERY_DISTANCE_KM)
        await self.bus.publish_agent_message(
            agent=self.name,
            target=self.inventory_agent.name,
            level="info",
            text=f"Task 2/5: Locate nearest {camp.region} stock for {items}.",
        )
        allocations, split_order = await self.inventory_agent.allocate(
            camp=camp, requested_items=items, requester=self.name
        )
        primary_alloc = allocations[0]

        # Stage 3: FleetAgent (same region first, then neighbor within MAX_DELIVERY_DISTANCE_KM)
        await self.bus.publish_agent_message(
            agent=self.name,
            target=self.fleet_agent.name,
            level="info",
            text=(
                f"Task 3/5: Assign available vehicle in {primary_alloc.region} for "
                f"{total_units} units from {primary_alloc.warehouse_name}."
            ),
        )
        vehicle = await self.fleet_agent.select_vehicle(
            origin_lat=primary_alloc.lat,
            origin_lon=primary_alloc.lon,
            origin_region=primary_alloc.region or camp.region,
            camp_lat=camp.lat,
            camp_lon=camp.lon,
            total_units=total_units,
            priority=request.priority,
            requested_items=items,
            danger_zones=danger_zones,
            emergency_level=emergency_level,
            situation_type=request.situation_type,
            injured_count=request.injured_count,
            requester=self.name,
        )

        # Stage 4: RouteAgent
        await self.bus.publish_agent_message(
            agent=self.name,
            target=self.route_agent.name,
            level="info",
            text=f"Task 4/5: Compute safe delivery corridor avoiding {len(danger_zones)} danger zone(s).",
        )
        selected_route, rejected_routes, route_explanation = await self.route_agent.plan_route(
            primary_warehouse=primary_alloc,
            camp=camp,
            vehicle=vehicle,
            danger_zones=danger_zones,
            requester=self.name,
        )

        if selected_route.distance_km > self.settings.max_delivery_distance_km:
            msg = (
                f"Rejected route {selected_route.name}: detour distance {selected_route.distance_km} km "
                f"exceeds MAX_DELIVERY_DISTANCE_KM ({self.settings.max_delivery_distance_km:.0f} km)."
            )
            await self.bus.publish_agent_message(
                agent=self.name, target="Swarm", level="alert", text=msg
            )
            raise NoAvailableVehicleError(msg)

        # Stage 5: Commander synthesis + DispatchAgent
        commander_summary = await self._synthesize_plan(
            camp=camp,
            items=items,
            priority=request.priority,
            allocations_text=", ".join(f"{a.warehouse_name} ({a.state})" for a in allocations),
            split_order=split_order,
            vehicle_name=vehicle.name,
            route_name=selected_route.name,
            route_explanation=route_explanation,
        )

        await self.bus.publish_agent_message(
            agent=self.name,
            target=self.dispatch_agent.name,
            level="info",
            text=f"Task 5/5: Execute dispatch & stock deduction. Plan: {commander_summary}",
        )

        order = await self.dispatch_agent.dispatch_order(
            camp=camp,
            requested_items=items,
            priority=request.priority,
            allocations=allocations,
            split_order=split_order,
            vehicle=vehicle,
            selected_route=selected_route,
            rejected_routes=rejected_routes,
            route_explanation=route_explanation,
            commander_summary=commander_summary,
            notes=request.notes,
            emergency_level=emergency_level,
            village=request.village,
            people_affected=request.people_affected,
            injured_count=request.injured_count,
            situation_type=request.situation_type,
            needs=request.needs,
            priority_score=village_assessment["priority_score"] if village_assessment else 0.0,
            requester=self.name,
            run_background_transit=run_background_transit,
        )
        return order

    async def _synthesize_plan(
        self,
        camp: ReliefCamp,
        items: Dict[str, int],
        priority: PriorityLevel,
        allocations_text: str,
        split_order: bool,
        vehicle_name: str,
        route_name: str,
        route_explanation: str,
    ) -> str:
        """Use Google ADK + Gemini to summarize the coordinated plan, with fallback."""
        prompt = (
            f"Summarize this disaster relief dispatch plan in ONE operational sentence (max 32 words): "
            f"Camp={camp.name} ({camp.state}), Priority={priority.value}, Supplies={items}, "
            f"Source={allocations_text} (split={split_order}), Vehicle={vehicle_name}, "
            f"Route={route_name}. Context: {route_explanation}"
        )
        adk_reply = await run_adk_reasoning(
            settings=self.settings,
            agent_name="commander_adk_agent",
            instruction=(
                "You are CommanderAgent orchestrating emergency disaster supply distribution across India. "
                "Respond in one crisp, authoritative operational sentence."
            ),
            prompt=prompt,
        )
        if adk_reply:
            return adk_reply.split("\n")[0].strip()

        split_note = " (split across 2 depots)" if split_order else ""
        return (
            f"Dispatched {sum(items.values())} units from {allocations_text}{split_note} "
            f"to {camp.name}, {camp.state} via {vehicle_name} on {route_name}."
        )

    async def simulate_disaster(
        self,
        disaster_type: Optional[HazardType] = None,
        region: Optional[str] = None,
        request_count: int = 3,
        run_background_transit: bool = True,
        emergency_level: EmergencyLevel = EmergencyLevel.NORMAL,
        village: Optional[str] = None,
        people_affected: int = 0,
        injured_count: int = 0,
    ) -> dict:
        """Pick an Indian disaster scenario (optionally filtered by region) and dispatch 3-5 requests."""
        matching_scenarios = INDIAN_DISASTER_SCENARIOS
        if region:
            by_region = [s for s in INDIAN_DISASTER_SCENARIOS if s.region.lower() == region.lower()]
            if by_region:
                matching_scenarios = by_region
        if disaster_type:
            by_type = [s for s in matching_scenarios if s.hazard_type == disaster_type]
            if by_type:
                matching_scenarios = by_type

        scenario = random.choice(matching_scenarios)
        hazard = disaster_type or scenario.hazard_type

        all_camps = await self.repo.list_camps()
        region_camps = [c for c in all_camps if c.region == scenario.region]
        if len(region_camps) < request_count:
            # Fill up from nearby camps if a smaller region (e.g. North-East has 3 camps) asks for 4-5
            extras = [c for c in all_camps if c.region != scenario.region]
            pool = region_camps + extras
        else:
            pool = region_camps

        # Prioritize camps in the scenario's state first, then others in region
        pool_sorted = sorted(pool, key=lambda c: (0 if c.state == scenario.state else 1, 0 if c.region == scenario.region else 1))
        selected_camps = pool_sorted[: min(request_count, len(pool_sorted))]

        zones = [
            DangerZone(
                id=f"sim-{scenario.region.lower()}-1",
                name=scenario.name,
                state=scenario.state,
                region=scenario.region,
                lat=scenario.center_lat,
                lon=scenario.center_lon,
                radius_km=scenario.radius_km,
                hazard_type=hazard,
                risk_level=RiskLevel.HIGH,
                precipitation_mm=42.0 if hazard in (HazardType.FLOOD, HazardType.HEAVY_RAIN) else 18.0,
                wind_speed_kmh=28.0 if hazard == HazardType.FLOOD else 68.0,
                advisory=scenario.advisory,
            ),
            DangerZone(
                id=f"sim-{scenario.region.lower()}-2",
                name=f"{scenario.state} Secondary Hazard Cell",
                state=scenario.state,
                region=scenario.region,
                lat=round(scenario.center_lat + 0.32, 4),
                lon=round(scenario.center_lon - 0.28, 4),
                radius_km=max(30.0, scenario.radius_km * 0.65),
                hazard_type=hazard,
                risk_level=RiskLevel.MEDIUM,
                precipitation_mm=19.0,
                wind_speed_kmh=46.0 if hazard == HazardType.STORM else 24.0,
                advisory=f"Secondary {hazard.value} buffer active in {scenario.state}.",
            ),
        ]

        await self.weather_agent.weather_service.set_simulated_danger_zones(zones)
        await self.bus.publish_agent_message(
            agent=self.name,
            target="Swarm",
            level="alert",
            text=(
                f"PAN-INDIA DISASTER SIMULATION: {scenario.name} ({scenario.state}, {scenario.region})! "
                f"Dispatching {len(selected_camps)} emergency relief orders."
            ),
            metadata={"scenario": scenario.name, "region": scenario.region, "hazard_type": hazard.value},
        )

        orders: List[ReliefOrder] = []
        errors: List[str] = []
        for idx, camp in enumerate(selected_camps):
            items = {
                "food": 150 + idx * 45,
                "water": 220 + idx * 60,
                "medicine": 70 + idx * 25,
                "blankets": 90 + idx * 30,
            }
            req = ReliefRequestInput(
                camp=camp.id,
                items=items,
                priority=PriorityLevel.CRITICAL if idx == 0 else PriorityLevel.HIGH,
                notes=f"Auto-dispatched for {scenario.name}",
                emergency_level=emergency_level,
                village=village,
                people_affected=people_affected,
                injured_count=injured_count,
                situation_type=SituationType.FLOOD if hazard == HazardType.FLOOD else None,
            )
            try:
                order = await self.handle_request(
                    req, run_background_transit=run_background_transit
                )
                orders.append(order)
            except Exception as exc:
                errors.append(f"{camp.name}: {exc}")

        return {
            "scenario_name": scenario.name,
            "region": scenario.region,
            "state": scenario.state,
            "hazard_type": hazard.value,
            "danger_zones": [z.model_dump() for z in zones],
            "orders_created": [o.model_dump() for o in orders],
            "errors": errors,
        }
