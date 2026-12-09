"""Database abstraction supporting Google Firestore with automatic in-memory fallback."""

from __future__ import annotations

import asyncio
import json
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Optional

from app.config import BASE_DIR, Settings
from app.models import (
    DangerZone,
    ReliefCamp,
    ReliefOrder,
    StockLevels,
    Vehicle,
    Warehouse,
)

logger = logging.getLogger(__name__)


class DatabaseRepository(ABC):
    """Unified repository interface for Firestore and in-memory persistence."""

    backend_name: str = "unknown"

    @abstractmethod
    async def seed_if_empty(self, data_dir: Path | None = None) -> bool:
        """Load seed warehouses, vehicles, and camps if collections are empty."""

    @abstractmethod
    async def list_warehouses(self) -> List[Warehouse]:
        """Return all warehouses."""

    @abstractmethod
    async def get_warehouse(self, warehouse_id: str) -> Optional[Warehouse]:
        """Return a single warehouse by ID."""

    @abstractmethod
    async def save_warehouse(self, warehouse: Warehouse) -> Warehouse:
        """Persist warehouse state (e.g. after stock deduction)."""

    @abstractmethod
    async def list_vehicles(self) -> List[Vehicle]:
        """Return all fleet vehicles."""

    @abstractmethod
    async def get_vehicle(self, vehicle_id: str) -> Optional[Vehicle]:
        """Return a vehicle by ID."""

    @abstractmethod
    async def save_vehicle(self, vehicle: Vehicle) -> Vehicle:
        """Persist vehicle position and status."""

    @abstractmethod
    async def list_camps(self) -> List[ReliefCamp]:
        """Return all relief camps."""

    @abstractmethod
    async def get_camp(self, camp_id_or_name: str) -> Optional[ReliefCamp]:
        """Find a camp by ID or case-insensitive name."""

    @abstractmethod
    async def list_orders(self) -> List[ReliefOrder]:
        """Return all relief orders sorted newest first."""

    @abstractmethod
    async def get_order(self, order_id: str) -> Optional[ReliefOrder]:
        """Return an order by ID."""

    @abstractmethod
    async def save_order(self, order: ReliefOrder) -> ReliefOrder:
        """Create or update an order."""

    @abstractmethod
    async def list_danger_zones(self) -> List[DangerZone]:
        """Return active danger zones."""

    @abstractmethod
    async def save_danger_zones(self, zones: List[DangerZone]) -> None:
        """Replace active danger zones."""


def _load_seed_json(data_dir: Path, filename: str) -> List[dict]:
    path = data_dir / filename
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


class InMemoryRepository(DatabaseRepository):
    """Thread/async-safe in-memory database implementing the exact Firestore contract."""

    backend_name = "in-memory"

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._warehouses: Dict[str, Warehouse] = {}
        self._vehicles: Dict[str, Vehicle] = {}
        self._camps: Dict[str, ReliefCamp] = {}
        self._orders: Dict[str, ReliefOrder] = {}
        self._danger_zones: Dict[str, DangerZone] = {}

    async def seed_if_empty(self, data_dir: Path | None = None) -> bool:
        target_dir = data_dir or (BASE_DIR / "data")
        async with self._lock:
            seeded = False
            if not self._warehouses:
                for row in _load_seed_json(target_dir, "warehouses.json"):
                    wh = Warehouse.model_validate(row)
                    self._warehouses[wh.id] = wh
                seeded = True
            if not self._vehicles:
                for row in _load_seed_json(target_dir, "vehicles.json"):
                    veh = Vehicle.model_validate(row)
                    self._vehicles[veh.id] = veh
                seeded = True
            if not self._camps:
                for row in _load_seed_json(target_dir, "camps.json"):
                    camp = ReliefCamp.model_validate(row)
                    self._camps[camp.id] = camp
                seeded = True
            return seeded

    async def list_warehouses(self) -> List[Warehouse]:
        async with self._lock:
            return [wh.model_copy(deep=True) for wh in self._warehouses.values()]

    async def get_warehouse(self, warehouse_id: str) -> Optional[Warehouse]:
        async with self._lock:
            wh = self._warehouses.get(warehouse_id)
            return wh.model_copy(deep=True) if wh else None

    async def save_warehouse(self, warehouse: Warehouse) -> Warehouse:
        async with self._lock:
            self._warehouses[warehouse.id] = warehouse.model_copy(deep=True)
            return warehouse.model_copy(deep=True)

    async def list_vehicles(self) -> List[Vehicle]:
        async with self._lock:
            return [v.model_copy(deep=True) for v in self._vehicles.values()]

    async def get_vehicle(self, vehicle_id: str) -> Optional[Vehicle]:
        async with self._lock:
            veh = self._vehicles.get(vehicle_id)
            return veh.model_copy(deep=True) if veh else None

    async def save_vehicle(self, vehicle: Vehicle) -> Vehicle:
        async with self._lock:
            self._vehicles[vehicle.id] = vehicle.model_copy(deep=True)
            return vehicle.model_copy(deep=True)

    async def list_camps(self) -> List[ReliefCamp]:
        async with self._lock:
            return [c.model_copy(deep=True) for c in self._camps.values()]

    async def get_camp(self, camp_id_or_name: str) -> Optional[ReliefCamp]:
        needle = camp_id_or_name.strip().lower()
        async with self._lock:
            if camp_id_or_name in self._camps:
                return self._camps[camp_id_or_name].model_copy(deep=True)
            for camp in self._camps.values():
                if camp.id.lower() == needle or camp.name.lower() == needle:
                    return camp.model_copy(deep=True)
            for camp in self._camps.values():
                if needle in camp.name.lower():
                    return camp.model_copy(deep=True)
            return None

    async def list_orders(self) -> List[ReliefOrder]:
        async with self._lock:
            orders = [o.model_copy(deep=True) for o in self._orders.values()]
        orders.sort(key=lambda o: o.created_at, reverse=True)
        return orders

    async def get_order(self, order_id: str) -> Optional[ReliefOrder]:
        async with self._lock:
            order = self._orders.get(order_id)
            return order.model_copy(deep=True) if order else None

    async def save_order(self, order: ReliefOrder) -> ReliefOrder:
        async with self._lock:
            self._orders[order.id] = order.model_copy(deep=True)
            return order.model_copy(deep=True)

    async def list_danger_zones(self) -> List[DangerZone]:
        async with self._lock:
            return [z.model_copy(deep=True) for z in self._danger_zones.values()]

    async def save_danger_zones(self, zones: List[DangerZone]) -> None:
        async with self._lock:
            self._danger_zones = {z.id: z.model_copy(deep=True) for z in zones}


class FirestoreRepository(DatabaseRepository):
    """Google Cloud Firestore persistence repository."""

    backend_name = "firestore"

    def __init__(self, client: object, prefix: str = "disaster_relief_") -> None:
        self._client = client
        self._prefix = prefix

    def _col(self, name: str):
        return self._client.collection(f"{self._prefix}{name}")

    async def seed_if_empty(self, data_dir: Path | None = None) -> bool:
        target_dir = data_dir or (BASE_DIR / "data")

        def _seed_sync() -> bool:
            seeded = False
            wh_col = self._col("warehouses")
            if not list(wh_col.limit(1).stream()):
                for row in _load_seed_json(target_dir, "warehouses.json"):
                    wh = Warehouse.model_validate(row)
                    wh_col.document(wh.id).set(wh.model_dump())
                seeded = True

            veh_col = self._col("vehicles")
            if not list(veh_col.limit(1).stream()):
                for row in _load_seed_json(target_dir, "vehicles.json"):
                    veh = Vehicle.model_validate(row)
                    veh_col.document(veh.id).set(veh.model_dump())
                seeded = True

            camp_col = self._col("camps")
            if not list(camp_col.limit(1).stream()):
                for row in _load_seed_json(target_dir, "camps.json"):
                    camp = ReliefCamp.model_validate(row)
                    camp_col.document(camp.id).set(camp.model_dump())
                seeded = True

            return seeded

        return await asyncio.to_thread(_seed_sync)

    async def list_warehouses(self) -> List[Warehouse]:
        def _run():
            return [
                Warehouse.model_validate(doc.to_dict())
                for doc in self._col("warehouses").stream()
            ]

        return await asyncio.to_thread(_run)

    async def get_warehouse(self, warehouse_id: str) -> Optional[Warehouse]:
        def _run():
            snap = self._col("warehouses").document(warehouse_id).get()
            return Warehouse.model_validate(snap.to_dict()) if snap.exists else None

        return await asyncio.to_thread(_run)

    async def save_warehouse(self, warehouse: Warehouse) -> Warehouse:
        def _run():
            self._col("warehouses").document(warehouse.id).set(warehouse.model_dump())
            return warehouse

        return await asyncio.to_thread(_run)

    async def list_vehicles(self) -> List[Vehicle]:
        def _run():
            return [
                Vehicle.model_validate(doc.to_dict())
                for doc in self._col("vehicles").stream()
            ]

        return await asyncio.to_thread(_run)

    async def get_vehicle(self, vehicle_id: str) -> Optional[Vehicle]:
        def _run():
            snap = self._col("vehicles").document(vehicle_id).get()
            return Vehicle.model_validate(snap.to_dict()) if snap.exists else None

        return await asyncio.to_thread(_run)

    async def save_vehicle(self, vehicle: Vehicle) -> Vehicle:
        def _run():
            self._col("vehicles").document(vehicle.id).set(vehicle.model_dump())
            return vehicle

        return await asyncio.to_thread(_run)

    async def list_camps(self) -> List[ReliefCamp]:
        def _run():
            return [
                ReliefCamp.model_validate(doc.to_dict())
                for doc in self._col("camps").stream()
            ]

        return await asyncio.to_thread(_run)

    async def get_camp(self, camp_id_or_name: str) -> Optional[ReliefCamp]:
        camps = await self.list_camps()
        needle = camp_id_or_name.strip().lower()
        for camp in camps:
            if camp.id.lower() == needle or camp.name.lower() == needle:
                return camp
        for camp in camps:
            if needle in camp.name.lower():
                return camp
        return None

    async def list_orders(self) -> List[ReliefOrder]:
        def _run():
            items = [
                ReliefOrder.model_validate(doc.to_dict())
                for doc in self._col("orders").stream()
            ]
            items.sort(key=lambda o: o.created_at, reverse=True)
            return items

        return await asyncio.to_thread(_run)

    async def get_order(self, order_id: str) -> Optional[ReliefOrder]:
        def _run():
            snap = self._col("orders").document(order_id).get()
            return ReliefOrder.model_validate(snap.to_dict()) if snap.exists else None

        return await asyncio.to_thread(_run)

    async def save_order(self, order: ReliefOrder) -> ReliefOrder:
        def _run():
            self._col("orders").document(order.id).set(order.model_dump())
            return order

        return await asyncio.to_thread(_run)

    async def list_danger_zones(self) -> List[DangerZone]:
        def _run():
            return [
                DangerZone.model_validate(doc.to_dict())
                for doc in self._col("danger_zones").stream()
            ]

        return await asyncio.to_thread(_run)

    async def save_danger_zones(self, zones: List[DangerZone]) -> None:
        def _run():
            col = self._col("danger_zones")
            for existing in col.stream():
                existing.reference.delete()
            for zone in zones:
                col.document(zone.id).set(zone.model_dump())

        await asyncio.to_thread(_run)


def create_repository(settings: Settings) -> DatabaseRepository:
    """Create Firestore repository if configured and reachable, else in-memory fallback."""
    if settings.use_firestore or settings.google_cloud_project:
        try:
            from google.cloud import firestore  # type: ignore

            project = settings.google_cloud_project or None
            client = firestore.Client(project=project)
            # Lightweight connectivity check
            list(
                client.collection(f"{settings.firestore_collection_prefix}healthcheck")
                .limit(1)
                .stream()
            )
            logger.info("Connected to Google Cloud Firestore (project=%s).", project or "default")
            return FirestoreRepository(client, prefix=settings.firestore_collection_prefix)
        except Exception as exc:
            logger.warning(
                "Firestore unavailable (%s). Falling back to in-memory repository.",
                exc,
            )
    else:
        logger.info("Using local in-memory repository (USE_FIRESTORE is false).")
    return InMemoryRepository()
