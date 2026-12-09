"""FleetAgent: tracks live pan-India vehicles, prefers same region first, and enforces range."""

from __future__ import annotations

from typing import List

from app.database import DatabaseRepository
from app.geo import haversine_km, region_priority_rank
from app.message_bus import MessageBus
from app.models import (
    DangerZone,
    EmergencyLevel,
    HazardType,
    ReliefOrder,
    PriorityLevel,
    Vehicle,
    VehicleStatus,
    VehicleType,
    SituationType,
)


class NoAvailableVehicleError(Exception):
    """Raised when no free vehicle meets availability or distance limits."""


class FleetAgent:
    """Monitors truck, boat, and ambulance fleet and prefers same-region units first."""

    name = "FleetAgent"

    @staticmethod
    def _required_vehicle_type(order: ReliefOrder) -> VehicleType | None:
        if order.situation_type and order.situation_type.value == "flood":
            return VehicleType.BOAT
        if (order.situation_type and order.situation_type.value == "medical") or order.injured_count > 0:
            return VehicleType.AMBULANCE
        return None

    async def suggested_vehicles(self, order: ReliefOrder) -> list[dict]:
        """Return available, capacity-fit vehicles ranked by proximity and capacity fit."""
        required_type = self._required_vehicle_type(order)
        vehicles = await self.repo.list_vehicles()
        candidates = []
        for vehicle in vehicles:
            if vehicle.status != VehicleStatus.AVAILABLE or vehicle.capacity < order.total_units:
                continue
            if required_type and vehicle.type != required_type:
                continue
            distance = haversine_km(vehicle.lat, vehicle.lon, order.camp_lat, order.camp_lon)
            candidates.append({"vehicle": vehicle, "distance_km": round(distance, 1),
                               "eta_minutes": round(distance / vehicle.speed_kmh * 60),
                               "capacity_excess": vehicle.capacity - order.total_units})
        return sorted(candidates, key=lambda row: (row["distance_km"], row["capacity_excess"]))

    async def auto_assign_vehicle(self, order: ReliefOrder) -> Vehicle:
        """Choose the fastest feasible available unit, with distance as a tie-breaker."""
        candidates = await self.suggested_vehicles(order)
        if not candidates:
            raise NoAvailableVehicleError("No available vehicle has suitable type and enough capacity.")
        return min(candidates, key=lambda row: (row["eta_minutes"], row["distance_km"]))["vehicle"]

    def __init__(
        self,
        repo: DatabaseRepository,
        bus: MessageBus,
        max_delivery_distance_km: float = 1500.0,
    ) -> None:
        self.repo = repo
        self.bus = bus
        self.max_delivery_distance_km = max_delivery_distance_km

    async def select_vehicle(
        self,
        origin_lat: float,
        origin_lon: float,
        origin_region: str,
        camp_lat: float,
        camp_lon: float,
        total_units: int,
        priority: PriorityLevel,
        requested_items: dict,
        danger_zones: List[DangerZone],
        emergency_level: EmergencyLevel = EmergencyLevel.NORMAL,
        situation_type: SituationType | None = None,
        injured_count: int = 0,
        requester: str = "CommanderAgent",
    ) -> Vehicle:
        """Prefer available vehicle in the same region first, then neighboring regions."""
        vehicles = await self.repo.list_vehicles()
        available = [v for v in vehicles if v.status == VehicleStatus.AVAILABLE]

        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="info",
            text=(
                f"Evaluating {len(available)}/{len(vehicles)} available fleet units "
                f"(preferring {origin_region} region) for {total_units} units."
            ),
        )

        if not available:
            msg = "All fleet vehicles across India are currently busy on active relief missions."
            await self.bus.publish_agent_message(
                agent=self.name, target=requester, level="alert", text=msg
            )
            raise NoAvailableVehicleError(msg)

        depot_to_camp_km = haversine_km(origin_lat, origin_lon, camp_lat, camp_lon)
        within_range = [
            v
            for v in available
            if (haversine_km(v.lat, v.lon, origin_lat, origin_lon) + depot_to_camp_km)
            <= self.max_delivery_distance_km
        ]
        if not within_range:
            msg = (
                f"Rejected fleet assignment: all available vehicles exceed "
                f"MAX_DELIVERY_DISTANCE_KM ({self.max_delivery_distance_km:.0f} km total corridor)."
            )
            await self.bus.publish_agent_message(
                agent=self.name, target=requester, level="alert", text=msg
            )
            raise NoAvailableVehicleError(msg)

        same_region_pool = [v for v in within_range if v.region == origin_region]
        candidate_pool = same_region_pool if same_region_pool else within_range

        if not same_region_pool:
            await self.bus.publish_agent_message(
                agent=self.name,
                target=requester,
                level="warning",
                text=(
                    f"No free vehicles in {origin_region}; reassigning from neighboring region "
                    f"within {self.max_delivery_distance_km:.0f} km."
                ),
            )

        capable = [v for v in candidate_pool if v.capacity >= total_units]
        if not capable:
            capable = [max(candidate_pool, key=lambda v: v.capacity)]

        if emergency_level == EmergencyLevel.CRITICAL:
            flood_case = situation_type == SituationType.FLOOD or any(
                z.hazard_type == HazardType.FLOOD
                and haversine_km(z.lat, z.lon, camp_lat, camp_lon) <= z.radius_km + 12
                for z in danger_zones
            )
            medical_case = situation_type == SituationType.MEDICAL or injured_count > 0
            emergency_types = {VehicleType.BOAT} if flood_case else ({VehicleType.AMBULANCE} if medical_case else {VehicleType.AMBULANCE, VehicleType.BOAT})
            emergency_pool = [v for v in within_range if v.capacity >= total_units and v.type in emergency_types]
            if emergency_pool:
                chosen = min(emergency_pool, key=lambda v: haversine_km(v.lat, v.lon, camp_lat, camp_lon) / v.speed_kmh)
                await self.bus.publish_agent_message(agent=self.name, target=requester, level="success",
                    text=f"Emergency priority: fastest suitable unit selected, {chosen.name} ({chosen.type.value}).",
                    metadata={"vehicle_id": chosen.id, "vehicle_type": chosen.type.value, "emergency": "CRITICAL"})
                return chosen
            raise NoAvailableVehicleError("No available ambulance or boat has enough capacity for this critical request.")

        flood_near_camp = any(
            z.hazard_type == HazardType.FLOOD
            and haversine_km(z.lat, z.lon, camp_lat, camp_lon) <= z.radius_km + 12.0
            for z in danger_zones
        )
        medicine_heavy = requested_items.get("medicine", 0) >= max(1, total_units * 0.4)

        def score_vehicle(veh: Vehicle) -> float:
            reg_rank = region_priority_rank(origin_region, veh.region)
            dist_to_wh = haversine_km(veh.lat, veh.lon, origin_lat, origin_lon)
            score = reg_rank * 120.0 + dist_to_wh * 1.1
            oversize_ratio = (veh.capacity - min(total_units, veh.capacity)) / max(1, veh.capacity)
            score += oversize_ratio * 10.0
            if flood_near_camp and veh.type == VehicleType.BOAT:
                score -= 35.0
            if (priority == PriorityLevel.CRITICAL or medicine_heavy) and veh.type == VehicleType.AMBULANCE:
                score -= 28.0
            if total_units >= 1800 and veh.type == VehicleType.TRUCK:
                score -= 15.0
            return score

        chosen = min(capable, key=score_vehicle)
        dist_km = haversine_km(chosen.lat, chosen.lon, origin_lat, origin_lon)

        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="success",
            text=(
                f"Assigned {chosen.name} ({chosen.type.value.upper()}, {chosen.state} [{chosen.region}], "
                f"~{chosen.speed_kmh:.0f} km/h, cap {chosen.capacity}, {dist_km} km from depot)."
            ),
            metadata={"vehicle_id": chosen.id, "vehicle_type": chosen.type.value, "region": chosen.region},
        )
        return chosen
