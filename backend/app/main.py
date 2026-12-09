"""FastAPI application entrypoint, security middleware, API routes, and SSE stream."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException, Path as APIPath, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from app.agents.commander_agent import CampNotFoundError, CommanderAgent
from app.agents.dispatch_agent import DispatchAgent
from app.agents.fleet_agent import FleetAgent, NoAvailableVehicleError
from app.agents.inventory_agent import InsufficientStockError, InventoryAgent
from app.agents.route_agent import RouteAgent
from app.agents.weather_agent import WeatherAgent
from app.agents.village_assessment_agent import VillageAssessmentAgent
from app.agents.medical_agent import MedicalAgent
from app.config import BASE_DIR, Settings, get_settings
from app.database import DatabaseRepository, create_repository
from app.message_bus import MessageBus
from app.models import AlertStatus, AlertStatusInput, AssignmentInput, INDIA_REGIONS, EmergencyLevel, HazardType, OrderStatus, ReliefRequestInput, SimulateDisasterInput, VehicleStatus
from app.weather_service import WeatherService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = PROJECT_ROOT / "frontend"


@dataclass
class SwarmContainer:
    settings: Settings
    repo: DatabaseRepository
    bus: MessageBus
    weather_service: WeatherService
    weather_agent: WeatherAgent
    inventory_agent: InventoryAgent
    fleet_agent: FleetAgent
    route_agent: RouteAgent
    dispatch_agent: DispatchAgent
    commander_agent: CommanderAgent
    village_agent: VillageAssessmentAgent
    medical_agent: MedicalAgent
    emergency_mode_active: bool = False


def build_container(
    settings: Optional[Settings] = None,
    repo: Optional[DatabaseRepository] = None,
    transit_step_delay: Optional[float] = None,
) -> SwarmContainer:
    """Wire together repository, services, message bus, and the 6 specialized agents."""
    cfg = settings or get_settings()
    repository = repo or create_repository(cfg)
    bus = MessageBus()
    weather_service = WeatherService(cache_ttl_seconds=cfg.weather_cache_ttl_seconds)

    weather_agent = WeatherAgent(repository, weather_service, bus)
    inventory_agent = InventoryAgent(
        repository,
        bus,
        max_delivery_distance_km=cfg.max_delivery_distance_km,
    )
    fleet_agent = FleetAgent(
        repository,
        bus,
        max_delivery_distance_km=cfg.max_delivery_distance_km,
    )
    route_agent = RouteAgent(cfg, bus)
    dispatch_agent = DispatchAgent(
        repository,
        bus,
        transit_step_delay=transit_step_delay,
    )
    village_agent = VillageAssessmentAgent(cfg, BASE_DIR / "data")
    medical_agent = MedicalAgent(cfg, bus, BASE_DIR / "data")
    commander_agent = CommanderAgent(
        settings=cfg,
        repo=repository,
        bus=bus,
        weather_agent=weather_agent,
        inventory_agent=inventory_agent,
        fleet_agent=fleet_agent,
        route_agent=route_agent,
        dispatch_agent=dispatch_agent,
        village_agent=village_agent,
    )
    return SwarmContainer(
        settings=cfg,
        repo=repository,
        bus=bus,
        weather_service=weather_service,
        weather_agent=weather_agent,
        inventory_agent=inventory_agent,
        fleet_agent=fleet_agent,
        route_agent=route_agent,
        dispatch_agent=dispatch_agent,
        commander_agent=commander_agent,
        village_agent=village_agent,
        medical_agent=medical_agent,
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Apply strict security headers and request size limits."""

    MAX_BODY_BYTES = 65_536

    def __init__(self, app):
        super().__init__(app)
        self._write_requests = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        if request.method in {"POST", "DELETE"} and request.url.path.startswith("/api/"):
            key = request.client.host if request.client else "unknown"
            now = time.monotonic()
            recent = self._write_requests[key]
            while recent and now - recent[0] > 60:
                recent.popleft()
            if len(recent) >= 60:
                return JSONResponse(status_code=429, content={"detail": "Write rate limit exceeded; retry shortly."})
            recent.append(now)
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.MAX_BODY_BYTES:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request payload too large."},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' https://unpkg.com https://maps.googleapis.com; "
            "style-src 'self' https://unpkg.com https://fonts.googleapis.com 'unsafe-inline'; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: https://*.tile.openstreetmap.org https://maps.gstatic.com https://maps.googleapis.com; "
            "connect-src 'self' https://api.open-meteo.com https://maps.googleapis.com; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self';"
        )
        return response


def create_app(container: Optional[SwarmContainer] = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = container.settings if container else get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        active_container = container or build_container(settings=settings)
        app.state.container = active_container
        seeded = await active_container.repo.seed_if_empty()
        await active_container.bus.publish_agent_message(
            agent="CommanderAgent",
            target="Swarm",
            level="info",
            text=(
                f"Swarm initialized on {active_container.repo.backend_name} store "
                f"(seeded={seeded}, model={active_container.settings.gemini_model})."
            ),
        )
        yield
        await active_container.dispatch_agent.shutdown()

    app = FastAPI(
        title="Disaster Relief Swarm",
        description="AI-powered multi-agent emergency response and supply chain coordination platform",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
    )

    static_dir = FRONTEND_DIR
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    def get_container(request: Request) -> SwarmContainer:
        return request.app.state.container

    @app.get("/", include_in_schema=False)
    async def serve_dashboard():
        index_path = static_dir / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Frontend assets not found.")
        return FileResponse(str(index_path))

    @app.get("/health")
    async def health_check(request: Request):
        c = get_container(request)
        warehouses = await c.repo.list_warehouses()
        vehicles = await c.repo.list_vehicles()
        camps = await c.repo.list_camps()
        return {
            "status": "healthy",
            "database": c.repo.backend_name,
            "gemini_configured": c.settings.has_gemini_key,
            "gemini_model": c.settings.gemini_model,
            "map_provider": "google" if c.settings.has_google_maps_key else "leaflet",
            "counts": {
                "warehouses": len(warehouses),
                "vehicles": len(vehicles),
                "camps": len(camps),
            },
        }

    @app.get("/api/config")
    async def get_public_config(request: Request):
        """Return safe client-side UI configuration without exposing backend secrets."""
        c = get_container(request)
        return {
            "map_provider": "google" if c.settings.has_google_maps_key else "leaflet",
            "google_maps_api_key": (
                c.settings.google_maps_api_key if c.settings.has_google_maps_key else None
            ),
            "gemini_enabled": c.settings.has_gemini_key,
            "gemini_model": c.settings.gemini_model,
            "database_backend": c.repo.backend_name,
            "max_delivery_distance_km": c.settings.max_delivery_distance_km,
            "regions": list(INDIA_REGIONS),
        }

    @app.get("/api/warehouses")
    async def list_warehouses(request: Request):
        c = get_container(request)
        warehouses = await c.repo.list_warehouses()
        return {"warehouses": [w.model_dump() for w in warehouses]}

    @app.get("/api/vehicles")
    async def list_vehicles(request: Request):
        c = get_container(request)
        vehicles = await c.repo.list_vehicles()
        return {"vehicles": [v.model_dump() for v in vehicles]}

    @app.get("/api/assignments")
    async def get_assignments(request: Request):
        c = get_container(request)
        vehicles = await c.repo.list_vehicles()
        orders = await c.repo.list_orders()
        active = [o for o in orders if o.status in {OrderStatus.PENDING, OrderStatus.DISPATCHED}]
        suggestions = {}
        for order in active:
            candidates = await c.fleet_agent.suggested_vehicles(order)
            suggestions[order.id] = [{"vehicle": row["vehicle"].model_dump(), "distance_km": row["distance_km"], "eta_minutes": row["eta_minutes"]} for row in candidates]
        in_transit = {o.id for o in orders if o.status == OrderStatus.IN_TRANSIT}
        rows = []
        for vehicle in vehicles:
            row = vehicle.model_dump()
            row["display_status"] = "en-route" if vehicle.assigned_order_id in in_transit else ("busy" if vehicle.status == VehicleStatus.BUSY else "available")
            rows.append(row)
        return {"vehicles": rows, "pending_orders": [o.model_dump() for o in active], "suggestions": suggestions}

    async def assign_order_vehicle(c: SwarmContainer, order_id: str, vehicle_id: str | None, auto: bool):
        order = await c.repo.get_order(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="Relief order not found.")
        if order.status not in {OrderStatus.PENDING, OrderStatus.DISPATCHED}:
            raise HTTPException(status_code=409, detail="Vehicle can only be assigned or changed before the order enters transit.")
        if auto:
            try:
                vehicle = await c.fleet_agent.auto_assign_vehicle(order)
            except NoAvailableVehicleError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        else:
            vehicle = await c.repo.get_vehicle(vehicle_id or "")
            if vehicle is None:
                raise HTTPException(status_code=404, detail="Vehicle not found.")
            if vehicle.status != VehicleStatus.AVAILABLE:
                raise HTTPException(status_code=409, detail="Vehicle is not available.")
            if vehicle.capacity < order.total_units:
                raise HTTPException(status_code=409, detail=f"Vehicle capacity {vehicle.capacity} is below order requirement {order.total_units}.")
            required = c.fleet_agent._required_vehicle_type(order)
            if required and vehicle.type != required:
                raise HTTPException(status_code=409, detail=f"This request requires a {required.value} vehicle.")
        old_vehicle_id = order.vehicle_id
        if old_vehicle_id and old_vehicle_id != vehicle.id:
            old_vehicle = await c.repo.get_vehicle(old_vehicle_id)
            if old_vehicle and old_vehicle.assigned_order_id == order.id:
                old_vehicle.status = VehicleStatus.AVAILABLE
                old_vehicle.assigned_order_id = None
                await c.repo.save_vehicle(old_vehicle)
                await c.bus.publish_event("vehicle_update", old_vehicle.model_dump())
        vehicle.status = VehicleStatus.BUSY
        vehicle.assigned_order_id = order.id
        if order.selected_route and order.selected_route.waypoints:
            vehicle.lat = order.selected_route.waypoints[0].lat
            vehicle.lon = order.selected_route.waypoints[0].lon
        await c.repo.save_vehicle(vehicle)
        order.vehicle_id, order.vehicle_name, order.vehicle_type = vehicle.id, vehicle.name, vehicle.type
        order.updated_at = datetime.now(timezone.utc).isoformat()
        await c.repo.save_order(order)
        await c.bus.publish_event("vehicle_update", vehicle.model_dump())
        await c.bus.publish_event("order_update", order.model_dump())
        await c.bus.publish_agent_message(agent="FleetAgent", target="Swarm", level="success",
            text=f"{'Auto-' if auto else 'Manual '}assignment: {vehicle.name} assigned to {order.id}.",
            metadata={"order_id": order.id, "vehicle_id": vehicle.id, "manual": not auto})
        return {"order": order.model_dump(), "vehicle": vehicle.model_dump()}

    @app.post("/api/assignments")
    async def post_assignment(request: Request, payload: AssignmentInput):
        c = get_container(request)
        return await assign_order_vehicle(c, payload.order_id, payload.vehicle_id, payload.auto_assign)

    @app.delete("/api/assignments/{order_id}")
    async def delete_assignment(request: Request, order_id: str = APIPath(min_length=3, max_length=64)):
        c = get_container(request)
        order = await c.repo.get_order(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="Relief order not found.")
        if order.status not in {OrderStatus.PENDING, OrderStatus.DISPATCHED}:
            raise HTTPException(status_code=409, detail="Vehicle cannot be unassigned after the order enters transit.")
        if order.vehicle_id:
            vehicle = await c.repo.get_vehicle(order.vehicle_id)
            if vehicle and vehicle.assigned_order_id == order.id:
                vehicle.status = VehicleStatus.AVAILABLE
                vehicle.assigned_order_id = None
                await c.repo.save_vehicle(vehicle)
                await c.bus.publish_event("vehicle_update", vehicle.model_dump())
        order.vehicle_id = order.vehicle_name = None
        order.vehicle_type = None
        await c.repo.save_order(order)
        await c.bus.publish_event("order_update", order.model_dump())
        await c.bus.publish_agent_message(agent="FleetAgent", target="Swarm", level="warning", text=f"Unassigned vehicle from {order.id}.")
        return {"order": order.model_dump()}

    @app.get("/api/camps")
    async def list_camps(request: Request):
        c = get_container(request)
        camps = await c.repo.list_camps()
        return {"camps": [camp.model_dump() for camp in camps]}

    @app.get("/api/villages")
    async def list_villages(request: Request):
        c = get_container(request)
        return {"villages": [v.model_dump() for v in c.village_agent.list_villages()], "simulated_data": True}

    @app.get("/api/villages/{village_id}/assessment")
    async def village_assessment(request: Request, village_id: str = APIPath(min_length=2, max_length=64),
                                 situation: str = Query(default="flood", min_length=3, max_length=20),
                                 emergency_level: EmergencyLevel = EmergencyLevel.NORMAL,
                                 people_affected: int | None = Query(default=None, ge=0, le=1000000),
                                 injured_count: int = Query(default=0, ge=0, le=1000000)):
        c = get_container(request)
        village = c.village_agent.get_village(village_id)
        if village is None:
            raise HTTPException(status_code=404, detail="Village not found.")
        if people_affected is not None and people_affected > village.population:
            raise HTTPException(status_code=422, detail="People affected cannot exceed the village population.")
        if situation not in {"flood", "cyclone", "landslide", "fire", "earthquake", "medical"}:
            raise HTTPException(status_code=422, detail="Unsupported situation type.")
        return await c.village_agent.assess(village, situation, emergency_level, people_affected, injured_count)

    @app.get("/api/emergency/status")
    async def emergency_status(request: Request):
        return {"active": get_container(request).emergency_mode_active}

    @app.post("/api/emergency/activate")
    async def emergency_activate(request: Request):
        c = get_container(request)
        c.emergency_mode_active = True
        await c.bus.publish_agent_message(agent="CommanderAgent", target="Swarm", level="alert", text="EMERGENCY MODE activated. New requests are treated as URGENT unless marked CRITICAL.")
        return {"active": True}

    @app.post("/api/emergency/deactivate")
    async def emergency_deactivate(request: Request):
        c = get_container(request)
        c.emergency_mode_active = False
        await c.bus.publish_agent_message(agent="CommanderAgent", target="Swarm", level="info", text="EMERGENCY MODE deactivated.")
        return {"active": False}

    @app.get("/api/queue")
    async def priority_queue(request: Request):
        c = get_container(request)
        active = {"PENDING", "DISPATCHED", "IN_TRANSIT"}
        orders = [o for o in await c.repo.list_orders() if o.status.value in active]
        level_rank = {EmergencyLevel.CRITICAL: 0, EmergencyLevel.URGENT: 1, EmergencyLevel.NORMAL: 2}
        orders.sort(key=lambda o: (level_rank[o.emergency_level], -o.priority_score, o.created_at))
        return {"requests": [o.model_dump() for o in orders]}

    @app.get("/api/alerts")
    async def list_alerts(request: Request):
        c = get_container(request)
        return {"alerts": [a.model_dump(mode="json") for a in c.medical_agent.alerts.values()], "simulated_sms_log": c.medical_agent.sms_log}

    @app.get("/api/medical-teams")
    async def list_medical_teams(request: Request):
        c = get_container(request)
        return {"medical_teams": [team.model_dump() for team in c.medical_agent.teams], "simulated_data": True}

    @app.post("/api/alerts/{alert_id}/acknowledge")
    async def acknowledge_alert(request: Request, alert_id: str = APIPath(min_length=3, max_length=64)):
        c = get_container(request)
        try:
            alert = await c.medical_agent.transition(alert_id, AlertStatus.ACKNOWLEDGED)
            return {"alert": alert.model_dump(mode="json")}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/alerts/{alert_id}/status")
    async def update_alert_status(request: Request, alert_id: str = APIPath(min_length=3, max_length=64), payload: AlertStatusInput = Body()):
        c = get_container(request)
        try:
            alert = await c.medical_agent.transition(alert_id, payload.status)
            return {"alert": alert.model_dump(mode="json")}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/orders")
    async def list_orders(request: Request):
        c = get_container(request)
        orders = await c.repo.list_orders()
        return {"orders": [o.model_dump() for o in orders]}

    @app.get("/api/weather")
    async def get_weather(request: Request, region: Optional[str] = None):
        c = get_container(request)
        conditions, danger_zones = await c.weather_agent.assess(
            region=region,
            requester="Dashboard",
        )
        return {
            "conditions": [cond.model_dump() for cond in conditions],
            "danger_zones": [zone.model_dump() for zone in danger_zones],
            "cache_ttl_seconds": c.settings.weather_cache_ttl_seconds,
            "region": region or "All",
        }

    @app.post("/api/requests", status_code=status.HTTP_201_CREATED)
    async def create_relief_request(request: Request, payload: ReliefRequestInput):
        c = get_container(request)
        try:
            if c.emergency_mode_active and payload.emergency_level == EmergencyLevel.NORMAL:
                payload.emergency_level = EmergencyLevel.URGENT
            village_record = c.village_agent.get_village(payload.village) if payload.village else None
            if village_record and payload.people_affected > village_record.population:
                raise HTTPException(status_code=422, detail="People affected cannot exceed the village population.")
            if payload.emergency_level in (EmergencyLevel.URGENT, EmergencyLevel.CRITICAL) or payload.injured_count > 0:
                village = c.village_agent.get_village(payload.village) if payload.village else None
                camp = await c.repo.get_camp(payload.camp)
                if village:
                    location = (village.name, village.state, village.lat, village.lon)
                elif camp:
                    location = (payload.village or camp.name, camp.state, camp.lat, camp.lon)
                else:
                    location = (payload.village or payload.camp, "India", 20.5937, 78.9629)
                await c.medical_agent.create_alert(village, *location, payload.emergency_level,
                    payload.people_affected, payload.injured_count, payload.needs or ["triage", "emergency_care"])
            order = await c.commander_agent.handle_request(payload)
            return {"order": order.model_dump()}
        except CampNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (InsufficientStockError, NoAvailableVehicleError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @app.post("/api/simulate-disaster", status_code=status.HTTP_201_CREATED)
    async def simulate_disaster(
        request: Request,
        payload: Optional[SimulateDisasterInput] = Body(default=None),
    ):
        c = get_container(request)
        params = payload or SimulateDisasterInput()
        selected_village = c.village_agent.get_village(params.village) if params.village else None
        if params.village and selected_village is None:
            raise HTTPException(status_code=404, detail="Village not found.")
        result = await c.commander_agent.simulate_disaster(
            disaster_type=params.disaster_type or (HazardType.FLOOD if selected_village else None),
            region=selected_village.region if selected_village else params.region,
            request_count=1 if selected_village else params.request_count,
            emergency_level=params.emergency_level,
            village=params.village,
            people_affected=params.people_affected,
            injured_count=params.injured_count,
        )
        return result

    @app.get("/api/stream")
    async def stream_events(request: Request):
        c = get_container(request)
        return StreamingResponse(
            c.bus.subscribe(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    cfg = get_settings()
    uvicorn.run("app.main:app", app_dir=str(BASE_DIR), host="0.0.0.0", port=cfg.port, reload=False)
