"""End-to-end Pan-India API and SSE integration tests."""

from __future__ import annotations

import asyncio


def test_health_and_seeded_entities(client):
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "healthy"
    assert body["database"] == "in-memory"
    assert body["counts"] == {"warehouses": 15, "vehicles": 24, "camps": 20}

    warehouses = client.get("/api/warehouses").json()["warehouses"]
    vehicles = client.get("/api/vehicles").json()["vehicles"]
    camps = client.get("/api/camps").json()["camps"]
    assert len(warehouses) == 15
    assert len(vehicles) == 24
    assert len(camps) == 20
    assert all(w["region"] and w["state"] for w in warehouses)
    assert all(c["region"] and c["state"] for c in camps)
    assert all(v["region"] for v in vehicles)


def test_weather_endpoint_relevant_scope_not_all_35_points(client):
    res_all = client.get("/api/weather")
    assert res_all.status_code == 200
    data_all = res_all.json()
    # Representative pan-India hub scan (<= 10 locations, never all 35)
    assert 5 <= len(data_all["conditions"]) <= 12
    assert data_all["cache_ttl_seconds"] == 600

    res_south = client.get("/api/weather?region=South")
    assert res_south.status_code == 200
    data_south = res_south.json()
    assert data_south["region"] == "South"
    assert all(c["region"] == "South" for c in data_south["conditions"])
    assert len(data_south["conditions"]) < 15


def test_create_relief_request_and_order_listing(client):
    res = client.post(
        "/api/requests",
        json={
            "camp": "camp-assam-kaziranga",
            "items": {"food": 120, "water": 200, "medicine": 40},
            "priority": "high",
            "notes": "Brahmaputra highway submerged",
        },
    )
    assert res.status_code == 201
    order = res.json()["order"]
    assert order["camp_id"] == "camp-assam-kaziranga"
    assert order["camp_state"] == "Assam"
    assert order["camp_region"] == "North-East"
    assert order["allocations"][0]["region"] == "North-East"
    assert order["status"] in {"DISPATCHED", "IN_TRANSIT", "DELIVERED"}
    assert order["selected_route"]["selected"] is True
    assert len(order["rejected_routes"]) >= 1

    orders_res = client.get("/api/orders")
    assert orders_res.status_code == 200
    assert any(o["id"] == order["id"] for o in orders_res.json()["orders"])


def test_create_request_list_quantities_format(client):
    res = client.post(
        "/api/requests",
        json={
            "camp": "Rajendranagar Flood Shelter",
            "items": ["food", "blankets"],
            "quantities": [80, 60],
            "priority": "medium",
        },
    )
    assert res.status_code == 201
    order = res.json()["order"]
    assert order["items"] == {"food": 80, "blankets": 60}
    assert order["total_units"] == 140


def test_simulate_disaster_with_region_filter(client):
    res = client.post(
        "/api/simulate-disaster",
        json={"region": "North-East", "request_count": 3},
    )
    assert res.status_code == 201
    data = res.json()
    assert data["region"] == "North-East"
    assert data["hazard_type"] == "flood"
    assert len(data["danger_zones"]) == 2
    assert len(data["orders_created"]) == 3
    assert all(o["camp_region"] == "North-East" for o in data["orders_created"])


def test_sse_stream_formats_history_frame(client):
    async def _read_first_frame():
        bus = client.app.state.container.bus
        gen = bus.subscribe()
        frame = await anext(gen)
        await gen.aclose()
        return frame

    frame = asyncio.run(_read_first_frame())
    assert frame.startswith("event: history\ndata: ")


def test_dashboard_html_served_with_pan_india_controls_and_a11y(client):
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    assert '<html lang="en">' in html
    assert "Skip to main content" in html
    assert 'aria-live="polite"' in html
    assert "<caption>" in html
    assert "Fit to India" in html
    assert "North-East" in html
    assert "disaster-region-select" in html
