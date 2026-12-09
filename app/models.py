"""Pydantic models, strict validation, and input sanitization."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ALLOWED_SUPPLY_ITEMS = ("food", "water", "medicine", "blankets")
INDIA_REGIONS = ("North", "South", "East", "West", "North-East")
CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
SAFE_TEXT_RE = re.compile(r"^[A-Za-z0-9\s\-_.,()/:]+$")


def sanitize_text(value: str, max_length: int = 120) -> str:
    """Strip control characters, normalize whitespace, and escape HTML chars."""
    cleaned = CONTROL_CHAR_RE.sub("", value).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        raise ValueError("Text field cannot be empty.")
    if len(cleaned) > max_length:
        raise ValueError(f"Text exceeds maximum length of {max_length} characters.")
    if "<" in cleaned or ">" in cleaned or "javascript:" in cleaned.lower():
        raise ValueError("Text contains disallowed markup or script content.")
    return html.escape(cleaned, quote=True)


class PriorityLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class HazardType(str, Enum):
    CLEAR = "clear"
    FLOOD = "flood"
    STORM = "storm"
    HEAVY_RAIN = "heavy_rain"


class VehicleType(str, Enum):
    TRUCK = "truck"
    BOAT = "boat"
    AMBULANCE = "ambulance"


class VehicleStatus(str, Enum):
    AVAILABLE = "available"
    BUSY = "busy"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


class EmergencyLevel(str, Enum):
    NORMAL = "NORMAL"
    URGENT = "URGENT"
    CRITICAL = "CRITICAL"


class SituationType(str, Enum):
    FLOOD = "flood"
    CYCLONE = "cyclone"
    LANDSLIDE = "landslide"
    FIRE = "fire"
    EARTHQUAKE = "earthquake"
    MEDICAL = "medical"


class Village(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    state: str = Field(..., min_length=2, max_length=80)
    region: str = Field(..., min_length=2, max_length=40)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    population: int = Field(..., ge=1)
    vulnerable_population: Dict[str, int]
    nearest_hospital_km: float = Field(..., ge=0, le=1000)
    risk_profile: Dict[str, RiskLevel]


class MedicalTeam(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    region: str = Field(..., min_length=2, max_length=40)
    state: str = Field(..., min_length=2, max_length=80)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    specialities: List[str] = Field(default_factory=list, max_length=12)
    staff_count: int = Field(..., ge=1, le=500)
    status: str = Field(default="available", pattern="^(available|busy|en-route)$")


class AlertStatus(str, Enum):
    SENT = "SENT"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    TEAM_EN_ROUTE = "TEAM_EN_ROUTE"
    ON_SITE = "ON_SITE"
    RESOLVED = "RESOLVED"


class AlertStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: AlertStatus


class AssignmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=3, max_length=64)
    vehicle_id: Optional[str] = Field(default=None, min_length=2, max_length=64)
    auto_assign: bool = False

    @model_validator(mode="after")
    def require_assignment_choice(self) -> "AssignmentInput":
        if self.auto_assign == (self.vehicle_id is not None):
            raise ValueError("Provide a vehicle_id for manual assignment or set auto_assign=true.")
        return self


class MedicalAlert(BaseModel):
    alert_id: str
    severity: EmergencyLevel
    village: str
    state: str
    affected_people_count: int = Field(..., ge=0)
    injured_count: int = Field(..., ge=0)
    medical_needs: List[str]
    nearest_team: MedicalTeam
    distance_km: float
    eta_minutes: int
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: AlertStatus = AlertStatus.SENT
    summary: str = ""


class StockLevels(BaseModel):
    model_config = ConfigDict(extra="forbid")

    food: int = Field(default=0, ge=0, le=1000000)
    water: int = Field(default=0, ge=0, le=1000000)
    medicine: int = Field(default=0, ge=0, le=1000000)
    blankets: int = Field(default=0, ge=0, le=1000000)


class Warehouse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    state: str = Field(default="", max_length=80)
    region: str = Field(..., min_length=2, max_length=120)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    capacity: int = Field(..., gt=0)
    stock: StockLevels


class ReliefCamp(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    state: str = Field(..., min_length=2, max_length=80)
    region: str = Field(..., min_length=2, max_length=120)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    population: int = Field(..., ge=0)
    urgency: PriorityLevel = PriorityLevel.MEDIUM


class Vehicle(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=120)
    type: VehicleType
    state: str = Field(default="", max_length=80)
    region: str = Field(default="South", min_length=2, max_length=60)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    capacity: int = Field(..., gt=0)
    speed_kmh: float = Field(default=50.0, gt=0, le=200)
    status: VehicleStatus = VehicleStatus.AVAILABLE
    assigned_order_id: Optional[str] = None
    heading: float = Field(default=0.0, ge=0, le=360)


class WeatherCondition(BaseModel):
    location_id: str
    location_name: str
    location_type: str  # "camp" | "warehouse" | "simulated"
    state: str = ""
    region: str = ""
    lat: float
    lon: float
    temperature_c: float
    precipitation_mm: float
    wind_speed_kmh: float
    weather_code: int = 0
    hazard_type: HazardType = HazardType.CLEAR
    risk_level: RiskLevel = RiskLevel.LOW
    radius_km: float = 0.0
    advisory: str = ""
    source: str = "open-meteo"
    updated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class DangerZone(BaseModel):
    id: str
    name: str
    state: str = ""
    region: str = ""
    lat: float
    lon: float
    radius_km: float = Field(..., gt=0, le=250)
    hazard_type: HazardType
    risk_level: RiskLevel
    precipitation_mm: float = 0.0
    wind_speed_kmh: float = 0.0
    advisory: str = ""


class RoutePoint(BaseModel):
    lat: float
    lon: float


class CandidateRoute(BaseModel):
    route_id: str
    name: str
    waypoints: List[RoutePoint]
    distance_km: float
    estimated_minutes: float
    danger_intersections: int
    max_risk: RiskLevel
    safety_score: float
    selected: bool = False


class ReliefRequestInput(BaseModel):
    """Strict input model for POST /api/requests."""

    model_config = ConfigDict(extra="forbid")

    camp: str = Field(..., min_length=2, max_length=100, description="Camp ID or name")
    items: Union[Dict[str, int], List[str]] = Field(
        ..., description="Mapping of item->qty or list of item names"
    )
    quantities: Optional[Union[Dict[str, int], List[int]]] = Field(
        default=None, description="Quantities when items is passed as a list"
    )
    priority: PriorityLevel = Field(default=PriorityLevel.HIGH)
    notes: Optional[str] = Field(default=None, max_length=240)
    emergency_level: EmergencyLevel = EmergencyLevel.NORMAL
    village: Optional[str] = Field(default=None, min_length=2, max_length=120)
    people_affected: int = Field(default=0, ge=0, le=1000000)
    injured_count: int = Field(default=0, ge=0, le=1000000)
    situation_type: Optional[SituationType] = None
    needs: List[str] = Field(default_factory=list, max_length=5)

    @field_validator("camp")
    @classmethod
    def validate_camp(cls, value: str) -> str:
        cleaned = sanitize_text(value, max_length=100)
        if not SAFE_TEXT_RE.match(cleaned):
            raise ValueError("Camp identifier contains invalid characters.")
        return cleaned

    @field_validator("notes")
    @classmethod
    def validate_notes(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return None
        return sanitize_text(value, max_length=240)

    @field_validator("village")
    @classmethod
    def validate_village(cls, value: Optional[str]) -> Optional[str]:
        return sanitize_text(value, max_length=120) if value else None

    @field_validator("needs")
    @classmethod
    def validate_needs(cls, values: List[str]) -> List[str]:
        allowed = {"water", "food", "medicine", "rescue", "shelter"}
        normalized = [sanitize_text(value, 24).lower() for value in values]
        if any(value not in allowed for value in normalized):
            raise ValueError("Needs must be water, food, medicine, rescue, or shelter.")
        return list(dict.fromkeys(normalized))

    @model_validator(mode="after")
    def validate_emergency_counts(self) -> "ReliefRequestInput":
        if self.injured_count > self.people_affected:
            raise ValueError("Injured count cannot exceed people affected.")
        return self

    @model_validator(mode="after")
    def normalize_items_and_quantities(self) -> "ReliefRequestInput":
        normalized: Dict[str, int] = {}

        if isinstance(self.items, dict):
            if self.quantities is not None:
                raise ValueError("Provide quantities inside 'items' dict or use list format, not both.")
            raw_pairs = list(self.items.items())
        elif isinstance(self.items, list):
            if not self.items:
                raise ValueError("At least one supply item is required.")
            if self.quantities is None:
                raise ValueError("'quantities' is required when 'items' is a list.")
            if isinstance(self.quantities, dict):
                raw_pairs = [(k, self.quantities.get(k, 0)) for k in self.items]
            elif isinstance(self.quantities, list):
                if len(self.quantities) != len(self.items):
                    raise ValueError("'quantities' list length must match 'items' list length.")
                raw_pairs = list(zip(self.items, self.quantities))
            else:
                raise ValueError("Invalid 'quantities' format.")
        else:
            raise ValueError("Invalid 'items' format.")

        for raw_key, raw_qty in raw_pairs:
            key = sanitize_text(str(raw_key), max_length=32).lower()
            if key not in ALLOWED_SUPPLY_ITEMS:
                raise ValueError(
                    f"Unsupported supply item '{key}'. Allowed: {', '.join(ALLOWED_SUPPLY_ITEMS)}."
                )
            if not isinstance(raw_qty, int) or isinstance(raw_qty, bool):
                raise ValueError(f"Quantity for '{key}' must be an integer.")
            if raw_qty <= 0 or raw_qty > 10000:
                raise ValueError(
                    f"Quantity for '{key}' must be between 1 and 10,000."
                )
            normalized[key] = normalized.get(key, 0) + raw_qty

        if not normalized:
            raise ValueError("Request must include at least one valid supply item.")

        self.items = normalized
        self.quantities = normalized
        return self

    def item_quantities(self) -> Dict[str, int]:
        assert isinstance(self.items, dict)
        return self.items


class WarehouseAllocation(BaseModel):
    warehouse_id: str
    warehouse_name: str
    state: str = ""
    region: str = ""
    lat: float
    lon: float
    items: Dict[str, int]
    distance_km: float


class ReliefOrder(BaseModel):
    id: str
    camp_id: str
    camp_name: str
    camp_state: str = ""
    camp_region: str = ""
    camp_lat: float
    camp_lon: float
    items: Dict[str, int]
    total_units: int
    priority: PriorityLevel
    status: OrderStatus
    allocations: List[WarehouseAllocation] = Field(default_factory=list)
    split_order: bool = False
    vehicle_id: Optional[str] = None
    vehicle_name: Optional[str] = None
    vehicle_type: Optional[VehicleType] = None
    selected_route: Optional[CandidateRoute] = None
    rejected_routes: List[CandidateRoute] = Field(default_factory=list)
    route_explanation: str = ""
    commander_summary: str = ""
    notes: Optional[str] = None
    emergency_level: EmergencyLevel = EmergencyLevel.NORMAL
    village: Optional[str] = None
    people_affected: int = 0
    injured_count: int = 0
    situation_type: Optional[SituationType] = None
    needs: List[str] = Field(default_factory=list)
    priority_score: float = 0.0
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class SimulateDisasterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disaster_type: Optional[HazardType] = Field(default=None)
    region: Optional[str] = Field(default=None, max_length=32)
    request_count: int = Field(default=3, ge=1, le=5)
    emergency_level: EmergencyLevel = EmergencyLevel.NORMAL
    village: Optional[str] = Field(default=None, min_length=2, max_length=120)
    people_affected: int = Field(default=0, ge=0, le=1000000)
    injured_count: int = Field(default=0, ge=0, le=1000000)

    @field_validator("village")
    @classmethod
    def validate_village(cls, value: Optional[str]) -> Optional[str]:
        return sanitize_text(value, max_length=120) if value else None

    @model_validator(mode="after")
    def validate_emergency_counts(self) -> "SimulateDisasterInput":
        if self.injured_count > self.people_affected:
            raise ValueError("Injured count cannot exceed people affected.")
        return self

    @field_validator("region")
    @classmethod
    def validate_region(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip() or value.strip().lower() == "all":
            return None
        cleaned = sanitize_text(value, max_length=32)
        for region in INDIA_REGIONS:
            if cleaned.lower() == region.lower():
                return region
        raise ValueError(f"Unsupported region '{cleaned}'. Allowed: {', '.join(INDIA_REGIONS)}.")


class AgentMessage(BaseModel):
    id: str
    timestamp: str
    agent: str
    target: str = "Swarm"
    level: str = "info"
    text: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
