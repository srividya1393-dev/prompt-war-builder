# Disaster Relief Swarm

An AI-powered multi-agent emergency response and supply chain coordination platform built with **FastAPI**, **Google ADK (Agent Development Kit)**, **Gemini**, **Google Cloud Firestore**, **Open-Meteo**, and **Google Maps / Leaflet**.

## Multi-Agent Swarm Architecture

Six specialized agents collaborate asynchronously over an event-driven `MessageBus` streamed to the live control room via Server-Sent Events (`/api/stream`):

1. **CommanderAgent** (`app/agents/commander_agent.py`): Orchestrates relief requests, delegates tasks across the 5 specialist agents, and synthesizes final operational plans using Google ADK + Gemini (with deterministic rule-based fallback).
2. **WeatherAgent** (`app/agents/weather_agent.py`): Polls Open-Meteo telemetry (cached for 10 minutes) across all Hyderabad & Telangana camps and warehouses, classifying `flood`, `storm`, and `heavy_rain` danger zones (`low` / `medium` / `high`).
3. **InventoryAgent** (`app/agents/inventory_agent.py`): Evaluates stock for `food`, `water`, `medicine`, and `blankets`, choosing the nearest single warehouse or automatically splitting orders across 2 warehouses.
4. **FleetAgent** (`app/agents/fleet_agent.py`): Tracks live positions and capacities of trucks, boats, and ambulances, picking the optimal available unit by proximity, capacity, and hazard type.
5. **RouteAgent** (`app/agents/route_agent.py`): Compares at least 2–3 candidate delivery corridors against active danger zones, picks the safest path, and uses Google ADK + Gemini to explain the decision in one sentence.
6. **DispatchAgent** (`app/agents/dispatch_agent.py`): Deducts warehouse stock, reserves vehicles, and executes the live order lifecycle (`PENDING -> DISPATCHED -> IN_TRANSIT -> DELIVERED`) with animated vehicle telemetry.
7. **MedicalAgent** (`app/agents/medical_agent.py`): Coordinates simulated medical team alerts for emergency cases.
8. **VillageAssessmentAgent** (`app/agents/village_assessment_agent.py`): Estimates village risk, supply quantities, and response priority with deterministic fallback.

## Features and problem statement mapping

| Problem | Feature | Implementation |
|---|---|---|
| Communities lack rapid triage during major incidents | Emergency Mode and Priority Queue | CRITICAL requests are ranked first; village assessments estimate exposed and vulnerable people, supplies, and priority. |
| Medical responders need reliable incident notification | Medical Alerts | Nearest simulated team, alert lifecycle, SSE, and mock SMS log. |
| Relief vehicles can be allocated inconsistently | Vehicle Assignment | Distance and capacity ranked suggestions, validated manual assignment, and FleetAgent auto-assignment. |

Village, population, and medical team records are **SIMULATED DATA** for demonstration and testing. They are not verified operational resources.

## Quickstart (Local)

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8080 --reload
```

Open `http://localhost:8080` in your browser.

- Without `GEMINI_API_KEY`, CommanderAgent and RouteAgent automatically use a deterministic rule-based fallback.
- Without `GOOGLE_MAPS_API_KEY`, the map automatically uses Leaflet + OpenStreetMap.
- Without Firestore credentials (`USE_FIRESTORE=false`), persistence automatically uses an in-memory repository implementing the same interface.

## Testing

```bash
pytest -v
```

## Security & Google Cloud Production Deployment (Cloud Run + Secret Manager)

- **Never commit `.env` or real API keys.** All credentials (`GEMINI_API_KEY`, `GOOGLE_MAPS_API_KEY`) are read exclusively from environment variables.
- In production on **Google Cloud Run**, store `GEMINI_API_KEY` and `GOOGLE_MAPS_API_KEY` in **Google Cloud Secret Manager** and mount them as environment secrets on deployment:

```bash
gcloud run deploy disaster-relief-swarm \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --set-env-vars "USE_FIRESTORE=true,GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID,GEMINI_MODEL=gemini-2.0-flash" \
  --set-secrets "GEMINI_API_KEY=gemini-api-key:latest,GOOGLE_MAPS_API_KEY=google-maps-key:latest"
```

## API Endpoints

- `POST /api/requests` — Create a validated relief request (`camp`, `items`, `quantities`, `priority`, optional `notes`)
- `POST /api/simulate-disaster` — Simulate a regional flood or storm and auto-dispatch relief orders
- `GET /api/orders` — List relief orders and timelines
- `GET /api/vehicles` — List fleet vehicles and live positions
- `GET /api/warehouses` — List regional warehouses and stock levels
- `GET /api/camps` — List relief camps
- `GET /api/villages` and `GET /api/villages/{id}/assessment` — Simulated village register and assessment
- `POST /api/emergency/activate`, `POST /api/emergency/deactivate`, `GET /api/emergency/status`, `GET /api/queue` — Emergency mode and priority queue
- `GET /api/alerts`, `POST /api/alerts/{id}/acknowledge`, `POST /api/alerts/{id}/status` — Medical alert lifecycle
- `GET /api/assignments`, `POST /api/assignments`, `DELETE /api/assignments/{order_id}` — Vehicle assignment management
- `GET /api/weather` — Weather telemetry and active danger zones (10-minute Open-Meteo cache)
- `GET /api/stream` — Server-Sent Events (SSE) stream for live agent messages, orders, weather, routes, and vehicles
- `data/villages.json` and `data/medical_teams.json` — **SIMULATED DATA** for village populations and medical teams
- `GET /health` — Service health and backend status
