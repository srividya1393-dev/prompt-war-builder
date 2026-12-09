# Disaster Relief Swarm

An AI-powered multi-agent emergency response and supply chain coordination platform built with **FastAPI**, **Google ADK (Agent Development Kit)**, **Gemini**, **Google Cloud Firestore**, **Open-Meteo**, and **Google Maps / Leaflet**.

## Multi-Agent Swarm Architecture

Eight specialized agents collaborate asynchronously over an event-driven `MessageBus` streamed to the live control room via Server-Sent Events (`/api/stream`):

1. **CommanderAgent** (`backend/app/agents/commander_agent.py`): Orchestrates relief requests, delegates tasks across the specialist agents, and synthesizes operational plans using ADK + Gemini with deterministic fallback.
2. **WeatherAgent** (`backend/app/agents/weather_agent.py`): Polls Open-Meteo telemetry and classifies flood, storm, and heavy-rain danger zones.
3. **InventoryAgent** (`backend/app/agents/inventory_agent.py`): Allocates supplies from the nearest warehouse and can split stock across warehouses.
4. **FleetAgent** (`backend/app/agents/fleet_agent.py`): Assigns trucks, boats, and ambulances by availability, proximity, capacity, and hazard type.
5. **RouteAgent** (`backend/app/agents/route_agent.py`): Compares routes against danger zones and explains the selected corridor.
6. **DispatchAgent** (`backend/app/agents/dispatch_agent.py`): Deducts stock, reserves vehicles, and runs the order lifecycle.
7. **MedicalAgent** (`backend/app/agents/medical_agent.py`): Coordinates simulated medical team alerts for emergency cases.
8. **VillageAssessmentAgent** (`backend/app/agents/village_assessment_agent.py`): Estimates village risk, supply quantities, and response priority with deterministic fallback.

## Repository Layout

```text
relief-swarm/
├── backend/
│   ├── app/
│   ├── data/
│   ├── tests/
│   └── requirements.txt
├── frontend/
│   ├── index.html
│   ├── styles.css
│   └── js/app.js
├── Dockerfile
├── README.md
└── .gitignore
```

## Features and problem statement mapping

| Problem | Feature | Implementation |
|---|---|---|
| Communities lack rapid triage during major incidents | Emergency Mode and Priority Queue | CRITICAL requests are ranked first; village assessments estimate exposed and vulnerable people, supplies, and priority. |
| Medical responders need reliable incident notification | Medical Alerts | Nearest simulated team, alert lifecycle, SSE, and mock SMS log. |
| Relief vehicles can be allocated inconsistently | Vehicle Assignment API | Distance and capacity ranked suggestions, validated manual assignment, and FleetAgent auto-assignment are available through the API. |

Village, population, and medical team records are **SIMULATED DATA** for demonstration and testing. They are not verified operational resources.

## Quickstart (Local)

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
# source .venv/bin/activate

pip install -r backend/requirements.txt
cp .env.example .env
uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8080 --reload
```

Open `http://localhost:8080` in your browser.

- Without `GEMINI_API_KEY`, CommanderAgent and RouteAgent automatically use a deterministic rule-based fallback.
- Without `GOOGLE_MAPS_API_KEY`, the map automatically uses Leaflet + OpenStreetMap.
- Without Firestore credentials (`USE_FIRESTORE=false`), persistence automatically uses an in-memory repository implementing the same interface.

## Testing

```bash
python -m pytest -v
```

## Security & Google Cloud Production Deployment (Cloud Run + Secret Manager)

- **Never commit `.env` or real API keys.** All credentials (`GEMINI_API_KEY`, `GOOGLE_MAPS_API_KEY`) are read exclusively from environment variables.
- The Dockerfile at the repository root builds the backend and frontend in the layout above. The app reads Cloud Run's `PORT` and uses the Cloud Run service identity for Firestore.
- Select a project, enable the required APIs, and create the Firestore database once before deployment. `GEMINI_API_KEY` and `GOOGLE_MAPS_API_KEY` are optional; without them the app uses deterministic summaries and Leaflet.

```bash
gcloud auth login
gcloud config set project YOUR_PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com firestore.googleapis.com
gcloud firestore databases create --location=asia-south1 --type=firestore-native
gcloud run deploy disaster-relief-swarm \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --set-env-vars "USE_FIRESTORE=true,GEMINI_MODEL=gemini-2.0-flash"
```

Grant the Cloud Run runtime service account `roles/datastore.user` on the project before deploying with Firestore. If Gemini or Google Maps keys are needed, create Secret Manager secrets and grant the same runtime identity `roles/secretmanager.secretAccessor`; do not put secret values in this command or in source files.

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
