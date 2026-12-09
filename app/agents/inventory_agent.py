"""InventoryAgent: locates relief stock preferring same region first, then neighbors within range."""

from __future__ import annotations

from typing import Dict, List, Tuple

from app.database import DatabaseRepository
from app.geo import haversine_km, region_priority_rank
from app.message_bus import MessageBus
from app.models import ReliefCamp, Warehouse, WarehouseAllocation


class InsufficientStockError(Exception):
    """Raised when combined stock within MAX_DELIVERY_DISTANCE_KM cannot satisfy an order."""


class InventoryAgent:
    """Checks warehouse inventories preferring same region first, then neighboring regions."""

    name = "InventoryAgent"

    def __init__(
        self,
        repo: DatabaseRepository,
        bus: MessageBus,
        max_delivery_distance_km: float = 1500.0,
    ) -> None:
        self.repo = repo
        self.bus = bus
        self.max_delivery_distance_km = max_delivery_distance_km

    async def allocate(
        self,
        camp: ReliefCamp,
        requested_items: Dict[str, int],
        requester: str = "CommanderAgent",
    ) -> Tuple[List[WarehouseAllocation], bool]:
        """Pick nearest same-region warehouse first; expand to neighboring regions if needed."""
        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="info",
            text=(
                f"Checking {camp.region} region warehouse inventory for {camp.name} "
                f"({camp.state}): {requested_items}."
            ),
        )

        warehouses = await self.repo.list_warehouses()
        with_distances: List[Tuple[int, float, Warehouse]] = [
            (
                region_priority_rank(camp.region, wh.region),
                haversine_km(wh.lat, wh.lon, camp.lat, camp.lon),
                wh,
            )
            for wh in warehouses
        ]

        eligible = [
            (reg_rank, dist, wh)
            for reg_rank, dist, wh in with_distances
            if dist <= self.max_delivery_distance_km
        ]
        rejected_far = [
            (dist, wh) for _, dist, wh in with_distances if dist > self.max_delivery_distance_km
        ]

        if not eligible:
            msg = (
                f"Rejected delivery for {camp.name} ({camp.state}): all warehouses exceed "
                f"MAX_DELIVERY_DISTANCE_KM ({self.max_delivery_distance_km:.0f} km)."
            )
            await self.bus.publish_agent_message(
                agent=self.name, target=requester, level="alert", text=msg
            )
            raise InsufficientStockError(msg)

        # Split into same-region vs neighboring-region lists sorted by (region_rank, distance)
        same_region = sorted(
            ((dist, wh) for rank, dist, wh in eligible if rank == 0),
            key=lambda pair: pair[0],
        )
        all_eligible_ranked = sorted(
            eligible, key=lambda entry: (entry[0], entry[1])
        )

        # 1. Single warehouse in SAME region
        for dist_km, wh in same_region:
            if self._has_full_stock(wh, requested_items):
                alloc = self._make_alloc(wh, requested_items, dist_km)
                await self.bus.publish_agent_message(
                    agent=self.name,
                    target=requester,
                    level="success",
                    text=(
                        f"Selected {wh.name} ({wh.state}, {wh.region} region, {dist_km} km) — "
                        f"full stock confirmed in-region."
                    ),
                )
                return [alloc], False

        # 2. Split across 2 warehouses in SAME region
        same_split = self._find_best_pair(same_region, requested_items)
        if same_split is not None:
            allocs = same_split
            await self.bus.publish_agent_message(
                agent=self.name,
                target=requester,
                level="warning",
                text=(
                    f"Single {camp.region} depot insufficient; split order within {camp.region} across "
                    f"{' + '.join(f'{a.warehouse_name} ({a.state})' for a in allocs)}."
                ),
            )
            return allocs, len(allocs) > 1

        # 3. Expand to neighboring regions (within MAX_DELIVERY_DISTANCE_KM)
        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="warning",
            text=(
                f"{camp.region} region stock insufficient; expanding search to neighboring regions "
                f"(limit {self.max_delivery_distance_km:.0f} km)."
            ),
        )

        for _, dist_km, wh in all_eligible_ranked:
            if wh.region == camp.region:
                continue
            if self._has_full_stock(wh, requested_items):
                alloc = self._make_alloc(wh, requested_items, dist_km)
                await self.bus.publish_agent_message(
                    agent=self.name,
                    target=requester,
                    level="warning",
                    text=(
                        f"Reassigned to neighboring {wh.region} depot {wh.name} ({wh.state}, "
                        f"{dist_km} km away) — full stock confirmed."
                    ),
                )
                return [alloc], False

        # 4. Cross-region 2-warehouse split within MAX_DELIVERY_DISTANCE_KM
        eligible_pairs_input = [(dist, wh) for _, dist, wh in all_eligible_ranked]
        cross_split = self._find_best_pair(eligible_pairs_input, requested_items)
        if cross_split is not None:
            await self.bus.publish_agent_message(
                agent=self.name,
                target=requester,
                level="warning",
                text=(
                    f"Split order across neighboring depots: "
                    f"{' + '.join(f'{a.warehouse_name} [{a.region}]' for a in cross_split)}."
                ),
            )
            return cross_split, len(cross_split) > 1

        far_note = (
            f" ({len(rejected_far)} depot(s) excluded beyond {self.max_delivery_distance_km:.0f} km limit)."
            if rejected_far
            else ""
        )
        msg = (
            f"Insufficient stock within {self.max_delivery_distance_km:.0f} km for {camp.name} "
            f"({camp.state}). Requested={requested_items}.{far_note}"
        )
        await self.bus.publish_agent_message(
            agent=self.name, target=requester, level="alert", text=msg
        )
        raise InsufficientStockError(msg)

    @staticmethod
    def _has_full_stock(wh: Warehouse, requested_items: Dict[str, int]) -> bool:
        stock_map = wh.stock.model_dump()
        return all(stock_map.get(item, 0) >= qty for item, qty in requested_items.items())

    @staticmethod
    def _make_alloc(wh: Warehouse, items: Dict[str, int], dist_km: float) -> WarehouseAllocation:
        return WarehouseAllocation(
            warehouse_id=wh.id,
            warehouse_name=wh.name,
            state=wh.state,
            region=wh.region,
            lat=wh.lat,
            lon=wh.lon,
            items=dict(items),
            distance_km=dist_km,
        )

    def _find_best_pair(
        self,
        ranked: List[Tuple[float, Warehouse]],
        requested_items: Dict[str, int],
    ) -> List[WarehouseAllocation] | None:
        pair_candidates: List[Tuple[float, Tuple[float, Warehouse], Tuple[float, Warehouse]]] = []
        for i in range(len(ranked)):
            for j in range(i + 1, len(ranked)):
                d1, w1 = ranked[i]
                d2, w2 = ranked[j]
                s1 = w1.stock.model_dump()
                s2 = w2.stock.model_dump()
                if all(s1.get(k, 0) + s2.get(k, 0) >= qty for k, qty in requested_items.items()):
                    pair_candidates.append((d1 + d2, (d1, w1), (d2, w2)))

        if not pair_candidates:
            return None

        pair_candidates.sort(key=lambda entry: entry[0])
        _, (d1, w1), (d2, w2) = pair_candidates[0]
        s1 = w1.stock.model_dump()
        alloc1: Dict[str, int] = {}
        alloc2: Dict[str, int] = {}
        for item, qty in requested_items.items():
            take1 = min(qty, s1.get(item, 0))
            take2 = qty - take1
            if take1 > 0:
                alloc1[item] = take1
            if take2 > 0:
                alloc2[item] = take2

        allocations: List[WarehouseAllocation] = []
        if alloc1:
            allocations.append(self._make_alloc(w1, alloc1, d1))
        if alloc2:
            allocations.append(self._make_alloc(w2, alloc2, d2))
        return allocations
