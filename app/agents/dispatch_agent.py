"""DispatchAgent: creates orders, deducts stock, and drives time-scaled live vehicle transit."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import List, Optional, Set

from app.database import DatabaseRepository
from app.geo import bearing_degrees
from app.message_bus import MessageBus
from app.models import (
    CandidateRoute,
    EmergencyLevel,
    OrderStatus,
    PriorityLevel,
    ReliefCamp,
    ReliefOrder,
    RoutePoint,
    StockLevels,
    Vehicle,
    VehicleStatus,
    SituationType,
    WarehouseAllocation,
)

logger = logging.getLogger(__name__)


class DispatchAgent:
    """Executes dispatch lifecycle: PENDING -> DISPATCHED -> IN_TRANSIT -> DELIVERED."""

    name = "DispatchAgent"

    def __init__(
        self,
        repo: DatabaseRepository,
        bus: MessageBus,
        transit_step_delay: Optional[float] = None,
        transit_steps_per_segment: int = 8,
    ) -> None:
        self.repo = repo
        self.bus = bus
        # When None, uses realistic time-scaled 20-40s duration per trip; small float overrides for fast tests.
        self.transit_step_delay = transit_step_delay
        self.transit_steps_per_segment = transit_steps_per_segment
        self._active_tasks: Set[asyncio.Task] = set()

    def compute_step_delay(
        self, distance_km: float, speed_kmh: float, point_count: int
    ) -> float:
        """Scale simulation step delay so long pan-India trips finish in 20-40 seconds on screen."""
        if self.transit_step_delay is not None:
            return self.transit_step_delay
        # Real-world hours = distance / speed; map into 20s..40s on-screen window
        real_hours = distance_km / max(15.0, speed_kmh)
        target_seconds = max(20.0, min(40.0, 20.0 + real_hours * 1.1))
        return target_seconds / max(1, point_count)

    async def dispatch_order(
        self,
        camp: ReliefCamp,
        requested_items: dict,
        priority: PriorityLevel,
        allocations: List[WarehouseAllocation],
        split_order: bool,
        vehicle: Vehicle,
        selected_route: CandidateRoute,
        rejected_routes: List[CandidateRoute],
        route_explanation: str,
        commander_summary: str,
        notes: Optional[str] = None,
        emergency_level: EmergencyLevel = EmergencyLevel.NORMAL,
        village: Optional[str] = None,
        people_affected: int = 0,
        injured_count: int = 0,
        situation_type: Optional[SituationType] = None,
        needs: Optional[list[str]] = None,
        priority_score: float = 0.0,
        requester: str = "CommanderAgent",
        run_background_transit: bool = True,
    ) -> ReliefOrder:
        """Create order, deduct warehouse stock, reserve vehicle, and initiate transit."""
        order_id = f"ORD-{uuid.uuid4().hex[:6].upper()}"
        total_units = sum(requested_items.values())
        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Deduct stock from allocated warehouses
        for alloc in allocations:
            wh = await self.repo.get_warehouse(alloc.warehouse_id)
            if wh is not None:
                stock_dict = wh.stock.model_dump()
                for item, qty in alloc.items.items():
                    stock_dict[item] = max(0, stock_dict.get(item, 0) - qty)
                wh.stock = StockLevels.model_validate(stock_dict)
                await self.repo.save_warehouse(wh)
                await self.bus.publish_event("warehouse_update", wh.model_dump())

        # 2. Reserve vehicle
        vehicle.status = VehicleStatus.BUSY
        vehicle.assigned_order_id = order_id
        if selected_route.waypoints:
            vehicle.lat = selected_route.waypoints[0].lat
            vehicle.lon = selected_route.waypoints[0].lon
            if len(selected_route.waypoints) > 1:
                vehicle.heading = bearing_degrees(
                    selected_route.waypoints[0].lat,
                    selected_route.waypoints[0].lon,
                    selected_route.waypoints[1].lat,
                    selected_route.waypoints[1].lon,
                )
        await self.repo.save_vehicle(vehicle)
        await self.bus.publish_event("vehicle_update", vehicle.model_dump())

        # 3. Create PENDING order
        order = ReliefOrder(
            id=order_id,
            camp_id=camp.id,
            camp_name=camp.name,
            camp_state=camp.state,
            camp_region=camp.region,
            camp_lat=camp.lat,
            camp_lon=camp.lon,
            items=requested_items,
            total_units=total_units,
            priority=priority,
            status=OrderStatus.PENDING,
            allocations=allocations,
            split_order=split_order,
            vehicle_id=vehicle.id,
            vehicle_name=vehicle.name,
            vehicle_type=vehicle.type,
            selected_route=selected_route,
            rejected_routes=rejected_routes,
            route_explanation=route_explanation,
            commander_summary=commander_summary,
            notes=notes,
            emergency_level=emergency_level,
            village=village,
            people_affected=people_affected,
            injured_count=injured_count,
            situation_type=situation_type,
            needs=needs or [],
            priority_score=priority_score,
            created_at=now_iso,
            updated_at=now_iso,
        )
        await self.repo.save_order(order)
        await self.bus.publish_event("order_update", order.model_dump())
        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="info",
            text=f"Order {order.id} created [PENDING] for {camp.name}, {camp.state} ({total_units} units).",
            metadata={"order_id": order.id, "status": order.status.value},
        )

        # 4. Transition PENDING -> DISPATCHED
        order.status = OrderStatus.DISPATCHED
        order.updated_at = datetime.now(timezone.utc).isoformat()
        await self.repo.save_order(order)
        await self.bus.publish_event("order_update", order.model_dump())
        await self.bus.publish_agent_message(
            agent=self.name,
            target="Swarm",
            level="success",
            text=(
                f"Order {order.id} DISPATCHED via {vehicle.name} (~{vehicle.speed_kmh:.0f} km/h) "
                f"along {selected_route.name} ({selected_route.distance_km} km, ETA {selected_route.estimated_minutes} min)."
            ),
            metadata={"order_id": order.id, "status": order.status.value},
        )

        if run_background_transit:
            task = asyncio.create_task(
                self._run_transit_lifecycle(
                    order_id=order.id,
                    vehicle_id=vehicle.id,
                    waypoints=selected_route.waypoints,
                    distance_km=selected_route.distance_km,
                    speed_kmh=vehicle.speed_kmh,
                )
            )
            self._active_tasks.add(task)
            task.add_done_callback(self._active_tasks.discard)

        return order

    async def _run_transit_lifecycle(
        self,
        order_id: str,
        vehicle_id: str,
        waypoints: List[RoutePoint],
        distance_km: float,
        speed_kmh: float,
    ) -> None:
        """Advance order DISPATCHED -> IN_TRANSIT -> DELIVERED while moving vehicle."""
        try:
            interpolated = self._interpolate_waypoints(waypoints, self.transit_steps_per_segment)
            step_delay = self.compute_step_delay(distance_km, speed_kmh, len(interpolated))

            # Leave a short DISPATCHED window for an operator to reassign before transit.
            await asyncio.sleep(max(0.6, min(0.8, step_delay)))
            order = await self.repo.get_order(order_id)
            if not order:
                return
            while order.vehicle_id is None and order.status == OrderStatus.DISPATCHED:
                await asyncio.sleep(0.1)
                order = await self.repo.get_order(order_id)
                if not order:
                    return
            if order.status != OrderStatus.DISPATCHED:
                return
            vehicle_id = order.vehicle_id or vehicle_id
            order.status = OrderStatus.IN_TRANSIT
            order.updated_at = datetime.now(timezone.utc).isoformat()
            await self.repo.save_order(order)
            await self.bus.publish_event("order_update", order.model_dump())
            await self.bus.publish_agent_message(
                agent=self.name,
                target="Swarm",
                level="info",
                text=f"Order {order_id} IN_TRANSIT to {order.camp_name}, {order.camp_state}.",
                metadata={"order_id": order_id, "status": OrderStatus.IN_TRANSIT.value},
            )

            for idx, pt in enumerate(interpolated):
                await asyncio.sleep(step_delay)
                veh = await self.repo.get_vehicle(vehicle_id)
                if not veh:
                    break
                next_pt = interpolated[min(idx + 1, len(interpolated) - 1)]
                if pt.lat != next_pt.lat or pt.lon != next_pt.lon:
                    veh.heading = bearing_degrees(pt.lat, pt.lon, next_pt.lat, next_pt.lon)
                veh.lat = pt.lat
                veh.lon = pt.lon
                await self.repo.save_vehicle(veh)
                await self.bus.publish_event("vehicle_update", veh.model_dump())

            order = await self.repo.get_order(order_id)
            if order:
                order.status = OrderStatus.DELIVERED
                order.updated_at = datetime.now(timezone.utc).isoformat()
                await self.repo.save_order(order)
                await self.bus.publish_event("order_update", order.model_dump())

            veh = await self.repo.get_vehicle(vehicle_id)
            if veh:
                veh.status = VehicleStatus.AVAILABLE
                veh.assigned_order_id = None
                if waypoints:
                    veh.lat = waypoints[-1].lat
                    veh.lon = waypoints[-1].lon
                await self.repo.save_vehicle(veh)
                await self.bus.publish_event("vehicle_update", veh.model_dump())

            await self.bus.publish_agent_message(
                agent=self.name,
                target="CommanderAgent",
                level="success",
                text=f"Order {order_id} DELIVERED! Vehicle {vehicle_id} returned to AVAILABLE.",
                metadata={"order_id": order_id, "status": OrderStatus.DELIVERED.value},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Error in transit lifecycle for %s: %s", order_id, exc)

    @staticmethod
    def _interpolate_waypoints(
        waypoints: List[RoutePoint], steps_per_segment: int
    ) -> List[RoutePoint]:
        if len(waypoints) < 2:
            return list(waypoints)
        points: List[RoutePoint] = []
        steps = max(2, steps_per_segment)
        for i in range(len(waypoints) - 1):
            a = waypoints[i]
            b = waypoints[i + 1]
            for s in range(steps):
                t = s / steps
                points.append(
                    RoutePoint(
                        lat=round(a.lat + (b.lat - a.lat) * t, 5),
                        lon=round(a.lon + (b.lon - a.lon) * t, 5),
                    )
                )
        points.append(waypoints[-1])
        return points

    async def shutdown(self) -> None:
        """Cancel any active background transit tasks cleanly."""
        tasks = list(self._active_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
