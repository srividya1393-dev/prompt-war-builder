"""RouteAgent: evaluates multiple candidate routes, avoids danger zones, and explains choice."""

from __future__ import annotations

from typing import List, Tuple

from app.agents.base import run_adk_reasoning
from app.config import Settings
from app.geo import build_candidate_routes
from app.message_bus import MessageBus
from app.models import CandidateRoute, DangerZone, ReliefCamp, Vehicle, WarehouseAllocation


class RouteAgent:
    """Builds and compares >= 2 candidate routes, picks the safest, and explains why in 1 sentence."""

    name = "RouteAgent"

    def __init__(self, settings: Settings, bus: MessageBus) -> None:
        self.settings = settings
        self.bus = bus

    async def plan_route(
        self,
        primary_warehouse: WarehouseAllocation,
        camp: ReliefCamp,
        vehicle: Vehicle,
        danger_zones: List[DangerZone],
        requester: str = "CommanderAgent",
    ) -> Tuple[CandidateRoute, List[CandidateRoute], str]:
        """Generate candidate routes, pick the safest, broadcast route event, and explain."""
        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="info",
            text=(
                f"Evaluating candidate delivery corridors from {primary_warehouse.warehouse_name} "
                f"to {camp.name} against {len(danger_zones)} active danger zone(s)."
            ),
        )

        candidates = build_candidate_routes(
            origin_lat=primary_warehouse.lat,
            origin_lon=primary_warehouse.lon,
            dest_lat=camp.lat,
            dest_lon=camp.lon,
            danger_zones=danger_zones,
            speed_kmh=vehicle.speed_kmh,
        )

        selected = candidates[0]
        rejected = candidates[1:]

        explanation = await self._explain_route(
            selected=selected,
            rejected=rejected,
            camp=camp,
            warehouse=primary_warehouse,
            danger_zones=danger_zones,
        )

        # Broadcast route drawing event so frontend animates chosen + rejected routes
        await self.bus.publish_event(
            "route_update",
            {
                "camp_id": camp.id,
                "selected": selected.model_dump(),
                "rejected": [r.model_dump() for r in rejected],
                "explanation": explanation,
            },
        )

        await self.bus.publish_agent_message(
            agent=self.name,
            target=requester,
            level="success",
            text=f"Selected {selected.name} ({selected.distance_km} km, safety {selected.safety_score}/100). {explanation}",
            metadata={
                "selected_route": selected.route_id,
                "candidate_count": len(candidates),
            },
        )
        return selected, rejected, explanation

    async def _explain_route(
        self,
        selected: CandidateRoute,
        rejected: List[CandidateRoute],
        camp: ReliefCamp,
        warehouse: WarehouseAllocation,
        danger_zones: List[DangerZone],
    ) -> str:
        """Use Google ADK + Gemini to write a concise 1-sentence justification, with fallback."""
        alt = rejected[0] if rejected else None
        prompt = (
            f"Explain in ONE clear, factual sentence (max 28 words) why '{selected.name}' "
            f"({selected.distance_km} km, {selected.danger_intersections} danger intersections, "
            f"safety score {selected.safety_score}/100) was chosen over '{alt.name if alt else 'alternate route'}' "
            f"({alt.distance_km if alt else 0} km, {alt.danger_intersections if alt else 0} danger intersections) "
            f"for delivering relief supplies from {warehouse.warehouse_name} to {camp.name} "
            f"with {len(danger_zones)} active weather hazard zone(s)."
        )
        adk_reply = await run_adk_reasoning(
            settings=self.settings,
            agent_name="route_adk_agent",
            instruction=(
                "You are RouteAgent in an emergency logistics swarm. "
                "Output exactly one concise sentence explaining the safest route choice."
            ),
            prompt=prompt,
        )
        if adk_reply:
            first_sentence = adk_reply.split("\n")[0].strip()
            if len(first_sentence) > 12:
                return first_sentence

        # Deterministic rule-based fallback
        if alt and alt.danger_intersections > selected.danger_intersections:
            return (
                f"{selected.name} was chosen over {alt.name} because it avoids "
                f"{alt.danger_intersections} hazard zone(s) while maintaining a {selected.safety_score}/100 safety score."
            )
        if danger_zones and selected.danger_intersections == 0:
            return (
                f"{selected.name} provides a {selected.distance_km} km hazard-free corridor "
                f"bypassing all {len(danger_zones)} active danger zone(s) in {selected.estimated_minutes} min."
            )
        return (
            f"{selected.name} offers the optimal {selected.distance_km} km path "
            f"({selected.estimated_minutes} min ETA) with the highest safety score ({selected.safety_score}/100)."
        )
