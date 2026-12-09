"""Deterministic village risk and relief supply assessment."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from app.agents.base import run_adk_reasoning
from app.config import Settings
from app.models import EmergencyLevel, Village


class VillageAssessmentAgent:
    """Estimates risk, supplies, and operational priority for seeded villages."""

    name = "VillageAssessmentAgent"

    def __init__(self, settings: Settings, data_dir: Path) -> None:
        self.settings = settings
        self.villages = [Village.model_validate(row) for row in json.loads((data_dir / "villages.json").read_text(encoding="utf-8"))]

    def list_villages(self) -> list[Village]:
        """Return the static simulated village register."""
        return list(self.villages)

    def get_village(self, village_id: str) -> Village | None:
        """Find a village by ID or case-insensitive name."""
        return next((v for v in self.villages if v.id == village_id or v.name.casefold() == village_id.casefold()), None)

    async def assess(self, village: Village, situation: str, emergency_level: EmergencyLevel = EmergencyLevel.NORMAL,
                     people_affected: int | None = None, injured_count: int = 0) -> dict[str, Any]:
        """Calculate deterministic supply needs and 0-100 priority, optionally summarize with Gemini."""
        at_risk_ratio = {"high": 0.35, "medium": 0.15, "low": 0.05}.get(village.risk_profile.get(situation, "low").value, 0.05)
        at_risk = min(village.population, people_affected or math.ceil(village.population * at_risk_ratio))
        vulnerable = sum(village.vulnerable_population.values())
        emergency_points = {EmergencyLevel.CRITICAL: 40, EmergencyLevel.URGENT: 20, EmergencyLevel.NORMAL: 5}[emergency_level]
        priority_people = people_affected if people_affected is not None else at_risk
        score = min(100.0, emergency_points + min(injured_count / 10, 1) * 20 + min(priority_people / 1000, 1) * 15
                    + (vulnerable / village.population) * 15 + min(village.nearest_hospital_km / 50, 1) * 10)
        supplies = {"water_litres": at_risk * 5, "food_packets": at_risk * 3,
                    "blankets": at_risk, "medicine_kits": math.ceil(at_risk / 10) + injured_count}
        summary = await run_adk_reasoning(self.settings, "village_assessment_agent",
            "Summarize this village relief assessment in one short operational sentence.",
            f"{village.name}, {village.state}; {situation}; at risk {at_risk}; priority {score:.1f}.")
        if not summary:
            summary = f"{at_risk} people at risk in {village.name}; prioritize medical and essential supply support."
        return {"village": village.model_dump(), "situation_type": situation, "people_at_risk": at_risk,
                "vulnerable_people": vulnerable, "vulnerable_groups": village.vulnerable_population,
                "supplies_needed": supplies, "priority_score": round(score, 2),
                "nearest_hospital_km": village.nearest_hospital_km, "summary": summary}
