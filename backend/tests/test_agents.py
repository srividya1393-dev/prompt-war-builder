"""Unit tests for the 6 specialized agents across Pan-India regions."""

from __future__ import annotations

import asyncio

import pytest

from app.agents.inventory_agent import InsufficientStockError
from app.models import (
    DangerZone,
    HazardType,
    OrderStatus,
    PriorityLevel,
    ReliefRequestInput,
    RiskLevel,
    StockLevels,
    VehicleStatus,
    VehicleType,
    WarehouseAllocation,
)
from app.weather_service import WeatherService, classify_weather_risk


def test_weather_classification_thresholds():
    h1, r1, _, _ = classify_weather_risk(22.0, 15.0, 65)
    assert h1 == HazardType.FLOOD
    assert r1 == RiskLevel.HIGH

    h2, r2, _, _ = classify_weather_risk(2.0, 52.0, 95)
    assert h2 == HazardType.STORM
    assert r2 == RiskLevel.HIGH

    h3, r3, _, _ = classify_weather_risk(8.0, 14.0, 61)
    assert h3 == HazardType.HEAVY_RAIN
    assert r3 == RiskLevel.MEDIUM

    h4, r4, _, _ = classify_weather_risk(0.0, 8.0, 0)
    assert h4 == HazardType.CLEAR
    assert r4 == RiskLevel.LOW


@pytest.mark.asyncio
async def test_weather_service_10_minute_cache():
    service = WeatherService(cache_ttl_seconds=600)
    calls = 0

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "current": {
                    "temperature_2m": 31.2,
                    "precipitation": 19.5,
                    "wind_speed_10m": 32.0,
                    "weather_code": 65,
                }
            }

    class FakeClient:
        async def get(self, url, params=None, timeout=6.0):
            nonlocal calls
            calls += 1
            return FakeResp()

    fake_client = FakeClient()
    c1 = await service.fetch_location_weather("camp-1", "Camp 1", "camp", 26.57, 93.17, state="Assam", region="North-East", client=fake_client)
    c2 = await service.fetch_location_weather("camp-1", "Camp 1", "camp", 26.57, 93.17, state="Assam", region="North-East", client=fake_client)
    assert calls == 1
    assert c1.risk_level == RiskLevel.HIGH
    assert c2.hazard_type == HazardType.FLOOD


@pytest.mark.asyncio
async def test_weather_agent_queries_only_relevant_locations(seeded_container):
    camp = await seeded_container.repo.get_camp("camp-assam-kaziranga")
    assert camp is not None
    conditions, _ = await seeded_container.weather_agent.assess(target_camp=camp)
    # Only the target camp + North-East warehouses (1 camp + 1 warehouse = 2 points, not 35)
    assert len(conditions) == 2


@pytest.mark.asyncio
async def test_inventory_agent_prefers_same_region_then_expands_to_neighbor(seeded_container):
    camp = await seeded_container.repo.get_camp("camp-assam-kaziranga")
    assert camp is not None
    # Normal request fits inside North-East (Guwahati)
    alloc1, split1 = await seeded_container.inventory_agent.allocate(
        camp=camp,
        requested_items={"medicine": 500},
    )
    assert split1 is False
    assert alloc1[0].region == "North-East"

    # Drain Guwahati medicine so same-region stock is insufficient -> expands to East (neighbor)
    guwahati = await seeded_container.repo.get_warehouse("wh-guwahati")
    assert guwahati is not None
    guwahati.stock = StockLevels(food=guwahati.stock.food, water=guwahati.stock.water, medicine=50, blankets=guwahati.stock.blankets)
    await seeded_container.repo.save_warehouse(guwahati)

    alloc2, split2 = await seeded_container.inventory_agent.allocate(
        camp=camp,
        requested_items={"medicine": 500},
    )
    assert split2 is False
    assert alloc2[0].region == "East"


@pytest.mark.asyncio
async def test_inventory_agent_splits_across_two_warehouses(seeded_container):
    camp = await seeded_container.repo.get_camp("camp-musi")
    assert camp is not None
    # Hyderabad depot has 1800 medicine; requesting 3500 forces splitting across 2 South depots
    allocations, split_flag = await seeded_container.inventory_agent.allocate(
        camp=camp,
        requested_items={"medicine": 3500},
    )
    assert split_flag is True
    assert len(allocations) == 2
    assert sum(a.items["medicine"] for a in allocations) == 3500


@pytest.mark.asyncio
async def test_inventory_agent_enforces_max_delivery_distance_km(seeded_container):
    camp = await seeded_container.repo.get_camp("camp-assam-dhemaji")
    assert camp is not None
    seeded_container.inventory_agent.max_delivery_distance_km = 50.0  # Too short for any depot
    with pytest.raises(InsufficientStockError, match="MAX_DELIVERY_DISTANCE_KM"):
        await seeded_container.inventory_agent.allocate(
            camp=camp,
            requested_items={"food": 100},
        )


@pytest.mark.asyncio
async def test_fleet_agent_prefers_same_region_and_boat_near_flood(seeded_container):
    camp = await seeded_container.repo.get_camp("camp-musi")
    assert camp is not None
    flood_zone = DangerZone(
        id="dz-flood-test",
        name="Musi Flood",
        state="Telangana",
        region="South",
        lat=camp.lat,
        lon=camp.lon,
        radius_km=15.0,
        hazard_type=HazardType.FLOOD,
        risk_level=RiskLevel.HIGH,
    )
    veh = await seeded_container.fleet_agent.select_vehicle(
        origin_lat=17.4399,
        origin_lon=78.4983,
        origin_region="South",
        camp_lat=camp.lat,
        camp_lon=camp.lon,
        total_units=800,
        priority=PriorityLevel.HIGH,
        requested_items={"food": 400, "water": 400},
        danger_zones=[flood_zone],
    )
    assert veh.region == "South"
    assert veh.type == VehicleType.BOAT
    assert veh.speed_kmh == 20.0
    assert veh.status == VehicleStatus.AVAILABLE


@pytest.mark.asyncio
async def test_dispatch_time_scaled_simulation_window(seeded_container):
    # Production DispatchAgent (transit_step_delay=None) scales trips to 20-40 seconds
    from app.agents.dispatch_agent import DispatchAgent

    prod_dispatch = DispatchAgent(seeded_container.repo, seeded_container.bus, transit_step_delay=None)
    short_total = prod_dispatch.compute_step_delay(distance_km=40, speed_kmh=50, point_count=25) * 25
    long_total = prod_dispatch.compute_step_delay(distance_km=1100, speed_kmh=50, point_count=25) * 25
    assert 20.0 <= short_total <= 40.0
    assert 20.0 <= long_total <= 40.0


@pytest.mark.asyncio
async def test_route_agent_avoids_danger_zone_and_explains(seeded_container):
    camp = await seeded_container.repo.get_camp("camp-odisha-puri")
    wh = await seeded_container.repo.get_warehouse("wh-kolkata")
    veh = await seeded_container.repo.get_vehicle("veh-east-trk-01")
    assert camp and wh and veh

    mid_lat = (wh.lat + camp.lat) / 2.0
    mid_lon = (wh.lon + camp.lon) / 2.0
    storm_zone = DangerZone(
        id="dz-mid-storm",
        name="Bay of Bengal Cyclone",
        state="Odisha",
        region="East",
        lat=mid_lat,
        lon=mid_lon,
        radius_km=35.0,
        hazard_type=HazardType.STORM,
        risk_level=RiskLevel.HIGH,
    )

    alloc = WarehouseAllocation(
        warehouse_id=wh.id,
        warehouse_name=wh.name,
        state=wh.state,
        region=wh.region,
        lat=wh.lat,
        lon=wh.lon,
        items={"food": 100},
        distance_km=360.0,
    )
    selected, rejected, explanation = await seeded_container.route_agent.plan_route(
        primary_warehouse=alloc,
        camp=camp,
        vehicle=veh,
        danger_zones=[storm_zone],
    )
    assert len(rejected) >= 1
    assert selected.danger_intersections == 0
    assert any(r.danger_intersections >= 1 for r in rejected)
    assert len(explanation) > 15


@pytest.mark.asyncio
async def test_commander_and_dispatch_full_lifecycle_and_stock_deduction(seeded_container):
    wh_before = await seeded_container.repo.get_warehouse("wh-secunderabad")
    assert wh_before is not None
    food_before = wh_before.stock.food

    req = ReliefRequestInput(
        camp="camp-musi",
        items={"food": 200, "water": 300},
        priority=PriorityLevel.CRITICAL,
    )
    order = await seeded_container.commander_agent.handle_request(
        req, run_background_transit=True
    )
    assert order.status == OrderStatus.DISPATCHED

    for _ in range(60):
        current = await seeded_container.repo.get_order(order.id)
        if current and current.status == OrderStatus.DELIVERED:
            break
        await asyncio.sleep(0.03)

    final_order = await seeded_container.repo.get_order(order.id)
    assert final_order is not None
    assert final_order.status == OrderStatus.DELIVERED

    wh_after = await seeded_container.repo.get_warehouse("wh-secunderabad")
    assert wh_after is not None
    assert wh_after.stock.food == food_before - 200

    veh_after = await seeded_container.repo.get_vehicle(order.vehicle_id)
    assert veh_after is not None
    assert veh_after.status == VehicleStatus.AVAILABLE
