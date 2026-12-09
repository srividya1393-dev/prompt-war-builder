"""Additional tests for Emergency Mode and village assessments."""

import json
import math

from app.models import EmergencyLevel, ReliefRequestInput, Village


def test_village_register_has_forty_simulated_records(client):
    response = client.get("/api/villages")
    assert response.status_code == 200
    assert response.json()["simulated_data"] is True
    assert len(response.json()["villages"]) == 40


def test_emergency_mode_can_activate_and_deactivate(client):
    assert client.get("/api/emergency/status").json() == {"active": False}
    assert client.post("/api/emergency/activate").json() == {"active": True}
    assert client.get("/api/emergency/status").json() == {"active": True}
    assert client.post("/api/emergency/deactivate").json() == {"active": False}


def test_village_assessment_supply_and_priority_formulas(client):
    response = client.get("/api/villages/vil-assam-majuli/assessment?situation=flood&emergency_level=CRITICAL&people_affected=1000&injured_count=10")
    assert response.status_code == 200
    assessment = response.json()
    assert assessment["supplies_needed"] == {"water_litres": 5000, "food_packets": 3000, "blankets": 1000, "medicine_kits": 110}
    village = assessment["village"]
    expected = min(100, 40 + 20 + 15 + sum(village["vulnerable_population"].values()) / village["population"] * 15 + min(village["nearest_hospital_km"] / 50, 1) * 10)
    assert assessment["priority_score"] == round(expected, 2)


def test_unknown_village_assessment_returns_404(client):
    assert client.get("/api/villages/no-such-village/assessment").status_code == 404


def test_unknown_situation_rejected(client):
    response = client.get("/api/villages/vil-assam-majuli/assessment?situation=volcano")
    assert response.status_code == 422


def test_emergency_mode_promotes_normal_requests_to_urgent(client):
    client.post("/api/emergency/activate")
    response = client.post("/api/requests", json={"camp":"camp-assam-kaziranga", "items":{"food":10}, "emergency_level":"NORMAL", "village":"Majuli River Island", "people_affected":10, "situation_type":"flood"})
    assert response.status_code == 201
    assert response.json()["order"]["emergency_level"] == "URGENT"


def test_relief_request_rejects_injured_more_than_affected():
    try:
        ReliefRequestInput(camp="camp-x", items={"food":1}, people_affected=2, injured_count=3)
    except ValueError as exc:
        assert "Injured count cannot exceed" in str(exc)
    else:
        raise AssertionError("invalid injured count was accepted")


def test_relief_request_rejects_unknown_needs():
    try:
        ReliefRequestInput(camp="camp-x", items={"food":1}, needs=["cash"])
    except ValueError as exc:
        assert "Needs must be" in str(exc)
    else:
        raise AssertionError("invalid need was accepted")


def test_medical_alert_automatically_created_for_critical_request(client):
    response = client.post("/api/requests", json={"camp":"camp-assam-kaziranga", "items":{"food":10}, "emergency_level":"CRITICAL", "village":"Majuli River Island", "people_affected":45, "injured_count":3, "situation_type":"flood", "needs":["medicine"]})
    assert response.status_code == 201
    alerts = client.get("/api/alerts").json()
    assert len(alerts["alerts"]) == 1
    alert = alerts["alerts"][0]
    assert alert["severity"] == "CRITICAL"
    assert alert["village"] == "Majuli River Island"
    assert alert["injured_count"] == 3
    assert len(alerts["simulated_sms_log"]) == 1
    assert alerts["simulated_sms_log"][0]["destination"] == "SIMULATED_TEAM_INBOX"


def test_medical_team_seed_contains_fifteen_simulated_teams(client):
    agent = client.app.state.container.medical_agent
    assert len(agent.teams) == 15
    assert all(team.status in {"available", "busy", "en-route"} for team in agent.teams)


def test_alert_nearest_team_and_eta_are_deterministic(client):
    agent = client.app.state.container.medical_agent
    village = client.app.state.container.village_agent.get_village("vil-assam-majuli")
    from app.geo import haversine_km
    expected = min(agent.teams, key=lambda t: haversine_km(village.lat, village.lon, t.lat, t.lon))
    response = client.post("/api/requests", json={"camp":"camp-assam-kaziranga", "items":{"food":10}, "emergency_level":"URGENT", "village":village.id, "people_affected":20})
    assert response.status_code == 201
    alert = client.get("/api/alerts").json()["alerts"][0]
    assert alert["nearest_team"]["id"] == expected.id
    assert alert["eta_minutes"] >= 0


def test_medical_alert_lifecycle_and_invalid_transition(client):
    client.post("/api/requests", json={"camp":"camp-assam-kaziranga", "items":{"food":10}, "emergency_level":"URGENT", "people_affected":20})
    alert_id = client.get("/api/alerts").json()["alerts"][0]["alert_id"]
    assert client.post(f"/api/alerts/{alert_id}/status", json={"status":"ON_SITE"}).status_code == 409
    assert client.post(f"/api/alerts/{alert_id}/acknowledge").json()["alert"]["status"] == "ACKNOWLEDGED"
    for next_status in ("TEAM_EN_ROUTE", "ON_SITE", "RESOLVED"):
        response = client.post(f"/api/alerts/{alert_id}/status", json={"status":next_status})
        assert response.status_code == 200
    assert client.get("/api/alerts").json()["alerts"][0]["status"] == "RESOLVED"


def test_medical_status_payload_rejects_unknown_status(client):
    assert client.post("/api/alerts/not-found/status", json={"status":"CANCELLED"}).status_code == 422


def _create_assignable_order(client, **extra):
    payload = {"camp":"camp-assam-kaziranga", "items":{"food":20}, **extra}
    response = client.post("/api/requests", json=payload)
    assert response.status_code == 201
    return response.json()["order"]


def test_assignment_list_returns_vehicles_and_ranked_suggestions(client):
    order = _create_assignable_order(client)
    data = client.get("/api/assignments").json()
    assert len(data["vehicles"]) == 24
    assert order["id"] in data["suggestions"]
    suggestions = data["suggestions"][order["id"]]
    assert suggestions
    assert [v["distance_km"] for v in suggestions] == sorted(v["distance_km"] for v in suggestions)


def test_manual_assignment_updates_order_vehicle_and_bus_log(client):
    order = _create_assignable_order(client)
    choices = client.get("/api/assignments").json()["suggestions"][order["id"]]
    response = client.post("/api/assignments", json={"order_id":order["id"], "vehicle_id":choices[0]["vehicle"]["id"]})
    assert response.status_code == 200
    assert response.json()["order"]["vehicle_id"] == choices[0]["vehicle"]["id"]
    messages = client.app.state.container.bus
    assert any("Manual assignment" in m.text for m in __import__("asyncio").run(messages.get_recent_messages()))


def test_manual_assignment_rejects_wrong_vehicle_type(client):
    order = _create_assignable_order(client, situation_type="flood")
    container = client.app.state.container
    vehicle = next(v for v in __import__("asyncio").run(container.repo.list_vehicles()) if v.type.value == "truck" and v.status.value == "available")
    response = client.post("/api/assignments", json={"order_id":order["id"], "vehicle_id":vehicle.id})
    assert response.status_code == 409
    assert "boat" in response.json()["detail"]


def test_manual_assignment_rejects_insufficient_capacity(client):
    order = _create_assignable_order(client, items={"food":1300})
    container = client.app.state.container
    vehicle = next(v for v in __import__("asyncio").run(container.repo.list_vehicles()) if v.capacity == 1200 and v.status.value == "available")
    response = client.post("/api/assignments", json={"order_id":order["id"], "vehicle_id":vehicle.id})
    assert response.status_code == 409
    assert "capacity" in response.json()["detail"]


def test_assignment_requires_manual_vehicle_or_auto_flag(client):
    assert client.post("/api/assignments", json={"order_id":"ORD-UNKNOWN"}).status_code == 422


def test_auto_assignment_selects_available_feasible_vehicle(client):
    order = _create_assignable_order(client, situation_type="medical")
    response = client.post("/api/assignments", json={"order_id":order["id"], "auto_assign":True})
    assert response.status_code == 200
    assert response.json()["vehicle"]["type"] == "ambulance"


def test_unassign_and_reassign_returns_previous_vehicle_to_available(client):
    order = _create_assignable_order(client)
    assert client.delete(f"/api/assignments/{order['id']}").status_code == 200
    refreshed = client.get("/api/assignments").json()
    assert all(v["assigned_order_id"] != order["id"] for v in refreshed["vehicles"])


def test_vehicle_assignment_is_rejected_after_transit(client):
    order = _create_assignable_order(client)
    repository = client.app.state.container.repo
    import asyncio
    from app.models import OrderStatus
    current = asyncio.run(repository.get_order(order["id"]))
    current.status = OrderStatus.IN_TRANSIT
    asyncio.run(repository.save_order(current))
    assert client.delete(f"/api/assignments/{order['id']}").status_code == 409


def test_critical_village_simulation_creates_one_critical_flood_case(client):
    response = client.post("/api/simulate-disaster", json={"village":"vil-assam-majuli", "emergency_level":"CRITICAL", "people_affected":80, "injured_count":4, "request_count":3})
    assert response.status_code == 201
    orders = response.json()["orders_created"]
    assert len(orders) == 1
    assert orders[0]["emergency_level"] == "CRITICAL"
    assert orders[0]["village"] == "vil-assam-majuli"
    assert orders[0]["situation_type"] == "flood"


def test_priority_queue_orders_critical_before_normal(client, monkeypatch):
    from app.models import EmergencyLevel, OrderStatus, ReliefOrder
    normal = ReliefOrder.model_construct(id="ORD-NORMAL", status=OrderStatus.PENDING, emergency_level=EmergencyLevel.NORMAL, priority_score=100, created_at="2026-01-01T00:00:00Z")
    critical = ReliefOrder.model_construct(id="ORD-CRIT", status=OrderStatus.PENDING, emergency_level=EmergencyLevel.CRITICAL, priority_score=0, created_at="2026-02-01T00:00:00Z")
    async def fake_list_orders():
        return [normal, critical]
    monkeypatch.setattr(client.app.state.container.repo, "list_orders", fake_list_orders)
    response = client.get("/api/queue")
    assert response.status_code == 200
    assert [row["id"] for row in response.json()["requests"]] == ["ORD-CRIT", "ORD-NORMAL"]


def test_medical_teams_endpoint_exposes_simulated_directory(client):
    data = client.get("/api/medical-teams").json()
    assert data["simulated_data"] is True
    assert len(data["medical_teams"]) == 15


def test_village_assessment_rejects_negative_counts(client):
    assert client.get("/api/villages/vil-assam-majuli/assessment?injured_count=-1").status_code == 422


def test_simulation_rejects_injuries_above_affected_people(client):
    response = client.post("/api/simulate-disaster", json={"village":"vil-assam-majuli", "people_affected":2, "injured_count":3})
    assert response.status_code == 422


def test_root_and_frontend_assets_serve_from_split_layout(client):
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "Disaster Relief Swarm" in dashboard.text
    assert "Vehicle Assignment" not in dashboard.text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/js/app.js").status_code == 200
    assert client.get("/health").status_code == 200
