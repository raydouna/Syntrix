"""Core data types for RescueSync simulation."""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from typing import Optional


class Priority(enum.IntEnum):
    """Emergency priority levels."""
    P1 = 1  # Critical: cardiac arrest, major trauma — exclusive corridor
    P2 = 2  # Standard: fracture, moderate injury — shared corridor


class LightPhase(enum.Enum):
    """Traffic light phases."""
    GREEN = "green"
    AMBER = "amber"
    RED = "red"


class VehicleStatus(enum.Enum):
    """Emergency vehicle operational status."""
    IDLE = "idle"
    DISPATCHED = "dispatched"
    EN_ROUTE = "en_route"
    ON_SCENE = "on_scene"
    RETURNING = "returning"


class MissionStatus(enum.Enum):
    """Mission lifecycle status."""
    PENDING = "pending"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class RoadType(enum.Enum):
    """Road classification affecting speed and capacity."""
    ARTERIAL = "arterial"      # 4 lanes, 50 km/h, high capacity
    COLLECTOR = "collector"    # 3 lanes, 40 km/h, medium capacity
    LOCAL = "local"            # 2 lanes, 30 km/h, low capacity


@dataclass
class Intersection:
    """A node in the urban network — holds a traffic light controller."""
    node_id: tuple[int, int]
    name: str = ""
    is_arterial_crossing: bool = False  # True if two arterials meet


@dataclass
class RoadSegment:
    """An edge in the urban network — a directional road between intersections."""
    from_node: tuple[int, int]
    to_node: tuple[int, int]
    road_type: RoadType = RoadType.LOCAL
    distance_m: float = 200.0          # meters
    speed_limit_kmh: float = 30.0      # km/h
    capacity: int = 20                  # max vehicles on segment
    current_vehicles: int = 0          # civilian vehicles currently on segment

    @property
    def base_travel_time_s(self) -> float:
        """Travel time in seconds at speed limit with no traffic."""
        return self.distance_m / (self.speed_limit_kmh / 3.6)

    @property
    def congestion_factor(self) -> float:
        """1.0 = free flow, increases with congestion. BPR formula simplified."""
        if self.capacity == 0:
            return 1.0
        ratio = self.current_vehicles / self.capacity
        return 1.0 + 0.15 * (ratio ** 4)  # BPR (Bureau of Public Roads) formula

    @property
    def actual_travel_time_s(self) -> float:
        """Travel time accounting for current congestion."""
        return self.base_travel_time_s * self.congestion_factor


@dataclass
class TrafficLightState:
    """State of a single traffic light at an intersection."""
    node_id: tuple[int, int]
    phase: LightPhase = LightPhase.RED
    time_in_phase_s: float = 0.0
    cycle_time_s: float = 90.0         # total cycle duration
    green_duration_s: float = 40.0     # green phase duration
    amber_duration_s: float = 4.0      # amber phase duration
    offset_s: float = 0.0             # offset for green wave coordination
    preempted: bool = False           # True if overridden by emergency
    preempted_by: Optional[str] = None  # mission_id that preempted


@dataclass
class EmergencyVehicle:
    """An emergency vehicle (ambulance, fire truck, etc.)."""
    vehicle_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "AMB-01"
    position: tuple[int, int] = (0, 0)
    status: VehicleStatus = VehicleStatus.IDLE
    speed_kmh: float = 60.0           # emergency speed on cleared corridor
    current_mission_id: Optional[str] = None


@dataclass
class Mission:
    """An emergency mission requiring corridor creation."""
    mission_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    priority: Priority = Priority.P2
    origin: tuple[int, int] = (0, 0)        # incident location
    destination: tuple[int, int] = (0, 0)    # hospital or target
    vehicle_id: Optional[str] = None
    status: MissionStatus = MissionStatus.PENDING
    corridor: list[tuple[int, int]] = field(default_factory=list)
    created_at_s: float = 0.0               # simulation time
    dispatched_at_s: Optional[float] = None
    completed_at_s: Optional[float] = None
    eta_s: Optional[float] = None
    actual_time_s: Optional[float] = None
    baseline_time_s: Optional[float] = None  # time without RescueSync
    preemptions_count: int = 0
    red_light_stops_avoided: int = 0


@dataclass
class CivilianVehicle:
    """A civilian vehicle for ambient traffic simulation."""
    vehicle_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    current_edge: Optional[tuple[tuple[int, int], tuple[int, int]]] = None
    route: list[tuple[int, int]] = field(default_factory=list)
    progress: float = 0.0  # 0.0 to 1.0 along current edge
    waiting_at_red: bool = False
