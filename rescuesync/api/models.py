"""
Pydantic models for API request/response schemas.
Separate from core dataclasses — these are the public API contract.
"""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field


# ── Requests ──────────────────────────────────────────────────────

class EmergencyRequest(BaseModel):
    priority: int = Field(2, ge=1, le=2, description="1=P1 critical, 2=P2 standard")
    origin_row: Optional[int] = Field(None, ge=0, le=11)
    origin_col: Optional[int] = Field(None, ge=0, le=11)
    destination_row: Optional[int] = Field(None, ge=0, le=11)
    destination_col: Optional[int] = Field(None, ge=0, le=11)


# ── Responses ─────────────────────────────────────────────────────

class PositionOut(BaseModel):
    row: int
    col: int


class VehicleOut(BaseModel):
    vehicle_id: str
    name: str
    position: PositionOut
    status: str
    current_mission_id: Optional[str] = None


class CorridorOut(BaseModel):
    mission_id: str
    priority: int
    vehicle_id: Optional[str]
    status: str
    path: list[PositionOut]
    eta_s: Optional[float]
    baseline_time_s: Optional[float]
    time_saved_s: Optional[float]
    preemptions_count: int
    origin: PositionOut
    destination: PositionOut


class EmergencyResponse(BaseModel):
    mission_id: str
    vehicle_assigned: Optional[str]
    corridor: Optional[CorridorOut]
    message: str


class KPIsOut(BaseModel):
    missions_completed: int
    missions_active: int
    avg_time_saved_pct: float
    avg_response_time_s: float
    total_preemptions: int
    total_red_lights_avoided: int
    civilian_vehicles: int
    sim_time_s: float
    sim_speed_factor: float


class IntersectionOut(BaseModel):
    row: int
    col: int
    phase: str        # "green", "amber", "red"
    preempted: bool
    road_type: str    # dominant type at this node


class NetworkStateOut(BaseModel):
    intersections: list[IntersectionOut]
    total_intersections: int
    active_corridors: int
    corridor_edges: list[list[PositionOut]]


class RealtimeFrame(BaseModel):
    """Payload pushed via WebSocket every tick."""
    ts: float                         # sim time
    vehicles: list[VehicleOut]
    corridors: list[CorridorOut]
    kpis: KPIsOut
    lights_preempted: list[PositionOut]
