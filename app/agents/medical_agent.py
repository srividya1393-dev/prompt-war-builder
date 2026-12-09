"""Medical incident alert coordination using simulated responder teams."""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.agents.base import run_adk_reasoning
from app.config import Settings
from app.geo import haversine_km
from app.message_bus import MessageBus
from app.models import AlertStatus, EmergencyLevel, MedicalAlert, MedicalTeam, Village


class MedicalAgent:
    """Finds an available simulated medical team and manages alert state."""

    name = "MedicalAgent"
    TRANSITIONS = {
        AlertStatus.SENT: {AlertStatus.ACKNOWLEDGED},
        AlertStatus.ACKNOWLEDGED: {AlertStatus.TEAM_EN_ROUTE},
        AlertStatus.TEAM_EN_ROUTE: {AlertStatus.ON_SITE},
        AlertStatus.ON_SITE: {AlertStatus.RESOLVED},
        AlertStatus.RESOLVED: set(),
    }

    def __init__(self, settings: Settings, bus: MessageBus, data_dir: Path) -> None:
        self.settings = settings
        self.bus = bus
        rows = json.loads((data_dir / "medical_teams.json").read_text(encoding="utf-8"))
        self.teams = [MedicalTeam.model_validate(row) for row in rows]
        self.alerts: dict[str, MedicalAlert] = {}
        self.sms_log: list[dict] = []

    async def create_alert(self, village: Village | None, name: str, state: str, lat: float, lon: float,
                           severity: EmergencyLevel, affected: int, injured: int, needs: list[str]) -> MedicalAlert:
        """Create and stream a nearest-team alert; notification channels are simulated only."""
        available = [team for team in self.teams if team.status == "available"]
        if not available:
            raise ValueError("No available medical teams at this time.")
        team = min(available, key=lambda row: haversine_km(lat, lon, row.lat, row.lon))
        distance = haversine_km(lat, lon, team.lat, team.lon)
        eta = math.ceil(distance / 40 * 60)
        summary = await run_adk_reasoning(self.settings, "medical_agent",
            "Write one concise medical dispatch alert summary.",
            f"{severity.value} at {name}, {state}; {affected} affected, {injured} injured; team {team.name}, ETA {eta} minutes.")
        alert = MedicalAlert(alert_id=f"ALT-{uuid.uuid4().hex[:8].upper()}", severity=severity, village=name,
            state=state, affected_people_count=affected, injured_count=injured, medical_needs=needs,
            nearest_team=team, distance_km=round(distance, 1), eta_minutes=eta,
            summary=summary or f"{team.name} assigned to {name}; estimated arrival in {eta} minutes.")
        self.alerts[alert.alert_id] = alert
        team.status = "busy"
        self.sms_log.append({"alert_id": alert.alert_id, "channel": "simulated_sms", "destination": "SIMULATED_TEAM_INBOX", "sent_at": alert.timestamp})
        await self.bus.publish_event("medical_alert", alert.model_dump(mode="json"))
        await self.bus.publish_agent_message(agent=self.name, target="Swarm", level="alert" if severity == EmergencyLevel.CRITICAL else "warning",
            text=f"{severity.value} medical alert for {name}, {state}; nearest team {team.name}, ETA {eta} min.",
            metadata={"alert_id": alert.alert_id, "team_id": team.id, "status": alert.status.value})
        return alert

    async def transition(self, alert_id: str, new_status: AlertStatus) -> MedicalAlert:
        """Advance an alert one valid step through its lifecycle and publish the update."""
        alert = self.alerts.get(alert_id)
        if alert is None:
            raise KeyError("Medical alert not found.")
        if new_status not in self.TRANSITIONS[alert.status]:
            raise ValueError(f"Invalid alert transition from {alert.status.value} to {new_status.value}.")
        alert.status = new_status
        if new_status == AlertStatus.TEAM_EN_ROUTE:
            alert.nearest_team.status = "en-route"
        elif new_status == AlertStatus.RESOLVED:
            alert.nearest_team.status = "available"
        await self.bus.publish_event("medical_alert", alert.model_dump(mode="json"))
        return alert
