"""Pydantic models for the ReliefSwarm world state and API requests."""
from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class ItemBundle(BaseModel):
    water: int = 0
    food: int = 0
    medicine: int = 0
    blankets: int = 0

    def total_units(self) -> int:
        return self.water + self.food + self.medicine + self.blankets

    def to_dict(self) -> Dict[str, int]:
        return {
            "water": self.water,
            "food": self.food,
            "medicine": self.medicine,
            "blankets": self.blankets,
        }


class RoadNode(BaseModel):
    id: str
    name: str
    lat: float
    lng: float


class RoadEdge(BaseModel):
    id: str
    from_node: str = Field(alias="from")
    to_node: str = Field(alias="to")
    name: str
    distance_km: float
    is_bridge: bool = False
    blocked: bool = False
    blocked_reason: Optional[str] = None

    model_config = {"populate_by_name": True}


class Warehouse(BaseModel):
    id: str
    name: str
    node_id: str
    lat: float
    lng: float
    stock: ItemBundle
    reserved: ItemBundle = Field(default_factory=ItemBundle)


class VehicleStatus(str, Enum):
    IDLE = "idle"
    EN_ROUTE = "en_route"
    DELIVERED = "delivered"
    BLOCKED = "blocked"
    REJECTED = "rejected"


class Vehicle(BaseModel):
    id: str
    name: str
    lat: float
    lng: float
    current_node: str
    capacity: int
    status: VehicleStatus = VehicleStatus.IDLE
    assigned_order_id: Optional[str] = None
    pickup_node: Optional[str] = None
    phase: str = ""
    route_nodes: List[str] = Field(default_factory=list)
    route_coords: List[List[float]] = Field(default_factory=list)
    route_segment_index: int = 0
    segment_progress: float = 0.0
    total_distance_km: float = 0.0


class Camp(BaseModel):
    id: str
    name: str
    node_id: str
    lat: float
    lng: float
    people: int
    needs: ItemBundle


class MedicalUrgency(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class OrderStatus(str, Enum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    BLOCKED = "blocked"
    REJECTED = "rejected"


class ReliefOrder(BaseModel):
    id: str
    camp_id: Optional[str] = None
    location_name: str
    target_node: str
    items: ItemBundle
    people: int
    medical_urgency: MedicalUrgency = MedicalUrgency.MEDIUM
    source: str = "camp_seed"
    raw_sos: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    status: OrderStatus = OrderStatus.PENDING
    assigned_warehouse_id: Optional[str] = None
    assigned_vehicle_id: Optional[str] = None
    route_nodes: List[str] = Field(default_factory=list)
    route_distance_km: float = 0.0
    coordinator_reason: Optional[str] = None
    agent_trace: List[str] = Field(default_factory=list)
    reroute_count: int = 0
    delivery_phase: str = ""
    approval_status: str = "approved"  # pending_approval | approved | rejected
    proposed_warehouse_id: Optional[str] = None
    proposed_vehicle_id: Optional[str] = None
    proposed_distance_km: Optional[float] = None
    rejected_plans: List[str] = Field(default_factory=list)


class HazardZone(BaseModel):
    id: str
    type: str  # "flood", "bridge_collapse", "weather"
    name: str
    lat: float
    lng: float
    radius_m: float
    description: str
    blocked_edges: List[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)


class AgentEvent(BaseModel):
    id: str
    timestamp: str = Field(default_factory=utc_now_iso)
    agent: str
    action: str
    detail: str
    level: str = "info"  # info, warning, danger, success
    used_gemini: bool = False
    order_id: Optional[str] = None


class WeatherStatus(BaseModel):
    location: str = "Bengaluru"
    lat: float = 12.9716
    lng: float = 77.5946
    temperature_c: Optional[float] = None
    precipitation_mm: Optional[float] = None
    rain_mm: Optional[float] = None
    wind_speed_kmh: Optional[float] = None
    weather_code: Optional[int] = None
    summary: str = "Not yet fetched"
    fetched_at: Optional[str] = None
    unavailable: bool = False


# Input limits keep requests small and coordinates inside a sane range.
MAX_SOS_CHARS = 1000


class SOSSubmitRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_SOS_CHARS)


class FloodTriggerRequest(BaseModel):
    area: Optional[str] = Field(default=None, max_length=120)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_m: float = Field(default=2200.0, gt=0, le=20000)


class BridgeCollapseRequest(BaseModel):
    edge_id: Optional[str] = Field(default=None, max_length=64)


class ModeToggleRequest(BaseModel):
    auto_mode: bool


class WeatherReportRequest(BaseModel):
    temperature_c: Optional[float] = Field(default=None, ge=-90, le=70)
    precipitation_mm: Optional[float] = Field(default=None, ge=0, le=2000)
    rain_mm: Optional[float] = Field(default=None, ge=0, le=2000)
    wind_speed_kmh: Optional[float] = Field(default=None, ge=0, le=500)
    weather_code: Optional[int] = Field(default=None, ge=0, le=99)
