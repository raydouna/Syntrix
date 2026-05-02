"""
Abstract traffic controller interface — the contract all implementations must follow.

This is the key architectural piece: everything above (corridor planner, dispatch,
API) talks to this interface. Everything below (simulation, NTCIP, OCIT, SPAT)
implements it. Swapping simulation for real hardware = changing one factory call.

Design choices:
- Async-ready: all methods that touch hardware are async (real controllers need I/O)
- Each controller manages ONE intersection (1:1 mapping node_id -> controller)
- A ControllerNetwork aggregates all controllers for the grid
- Health monitoring built in: every controller reports its status
- Graceful degradation: if a controller fails, the light reverts to normal cycling
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from rescuesync.models.types import LightPhase


class ControllerStatus(enum.Enum):
    """Operational status of a traffic controller."""
    ONLINE = "online"           # Normal operation
    PREEMPTED = "preempted"     # Under emergency preemption
    DEGRADED = "degraded"       # Partial functionality
    OFFLINE = "offline"         # Not responding
    MAINTENANCE = "maintenance" # Manually taken offline


class ProtocolType(enum.Enum):
    """Supported communication protocols."""
    SIMULATED = "simulated"     # In-memory simulation
    NTCIP = "ntcip"             # NTCIP 1202 (SNMP-based, US/international)
    OCIT = "ocit"               # OCIT-C (TCP-based, European)
    SPAT = "spat"               # ETSI SPAT-EM (UDP broadcast, V2X)


@dataclass
class ControllerInfo:
    """Metadata about a traffic controller."""
    node_id: tuple[int, int]
    protocol: ProtocolType
    status: ControllerStatus = ControllerStatus.ONLINE
    manufacturer: str = ""       # "siemens", "swarco", "yunex"
    model: str = ""              # "ACTROS", "Traffy", etc.
    firmware_version: str = ""
    ip_address: str = ""
    port: int = 0
    last_heartbeat_s: float = 0.0
    error_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PreemptionRequest:
    """Standardized preemption request across all protocols."""
    node_id: tuple[int, int]
    mission_id: str
    priority: int               # 1 = P1, 2 = P2
    requested_phase: LightPhase = LightPhase.GREEN
    hold_duration_s: float = 10.0
    approach_direction: str = "" # "north", "south", "east", "west"


@dataclass
class PreemptionResponse:
    """Standardized response to a preemption request."""
    success: bool
    node_id: tuple[int, int]
    previous_phase: LightPhase = LightPhase.RED
    transition_time_s: float = 0.0  # time until light actually changes
    message: str = ""


@dataclass
class PhaseStatus:
    """Current phase status of a controller."""
    node_id: tuple[int, int]
    phase: LightPhase
    time_in_phase_s: float = 0.0
    cycle_time_s: float = 0.0
    preempted: bool = False
    preempted_by: Optional[str] = None


class TrafficController(ABC):
    """
    Abstract interface for a single intersection's traffic controller.

    Every protocol implementation (simulated, NTCIP, OCIT, SPAT) must
    implement all abstract methods. The simulation engine and API only
    interact through this interface.
    """

    def __init__(self, node_id: tuple[int, int], info: ControllerInfo):
        self.node_id = node_id
        self.info = info

    # ── Phase queries ──────────────────────────────────────────────

    @abstractmethod
    async def get_phase(self) -> PhaseStatus:
        """Get the current signal phase of this intersection."""
        ...

    @abstractmethod
    async def get_time_until_green(self, sim_time: float) -> float:
        """Estimate seconds until the next green phase (0 if already green)."""
        ...

    # ── Preemption ─────────────────────────────────────────────────

    @abstractmethod
    async def preempt(self, request: PreemptionRequest) -> PreemptionResponse:
        """
        Request emergency preemption — force the signal to green.

        The controller must:
        1. Acknowledge the request
        2. Transition safely (amber phase if needed)
        3. Hold green for the requested duration
        4. Return to normal cycling after release
        """
        ...

    @abstractmethod
    async def release_preemption(self, mission_id: str) -> bool:
        """Release a preemption held by the given mission. Returns True if released."""
        ...

    # ── Health monitoring ──────────────────────────────────────────

    @abstractmethod
    async def healthcheck(self) -> ControllerStatus:
        """Check if the controller is responsive and operational."""
        ...

    # ── Lifecycle ──────────────────────────────────────────────────

    @abstractmethod
    async def connect(self) -> bool:
        """Establish connection to the controller. Returns True on success."""
        ...

    @abstractmethod
    async def disconnect(self):
        """Gracefully disconnect from the controller."""
        ...


class ControllerNetwork:
    """
    Aggregates all traffic controllers in the network.

    Provides the same high-level interface as TrafficLightManager but
    delegates to individual protocol-specific controllers. This is the
    drop-in replacement that the simulation engine and API use.
    """

    def __init__(self):
        self.controllers: dict[tuple[int, int], TrafficController] = {}
        self._protocol_stats: dict[ProtocolType, int] = {}

    def register(self, controller: TrafficController):
        """Register a controller for an intersection."""
        self.controllers[controller.node_id] = controller
        proto = controller.info.protocol
        self._protocol_stats[proto] = self._protocol_stats.get(proto, 0) + 1

    async def connect_all(self) -> dict[tuple[int, int], bool]:
        """Connect to all registered controllers. Returns success map."""
        results = {}
        for node_id, ctrl in self.controllers.items():
            try:
                results[node_id] = await ctrl.connect()
            except Exception:
                results[node_id] = False
                ctrl.info.status = ControllerStatus.OFFLINE
        return results

    async def disconnect_all(self):
        """Disconnect all controllers."""
        for ctrl in self.controllers.values():
            try:
                await ctrl.disconnect()
            except Exception:
                pass

    async def get_phase(self, node_id: tuple[int, int]) -> LightPhase:
        """Get current phase at an intersection."""
        ctrl = self.controllers.get(node_id)
        if ctrl is None:
            return LightPhase.RED
        status = await ctrl.get_phase()
        return status.phase

    async def is_green(self, node_id: tuple[int, int]) -> bool:
        return (await self.get_phase(node_id)) == LightPhase.GREEN

    async def preempt(self, node_id: tuple[int, int], mission_id: str, priority: int = 2) -> bool:
        """Preempt an intersection. Returns True if the phase changed."""
        ctrl = self.controllers.get(node_id)
        if ctrl is None:
            return False
        request = PreemptionRequest(
            node_id=node_id, mission_id=mission_id, priority=priority
        )
        response = await ctrl.preempt(request)
        return response.success

    async def release_preemption(self, node_id: tuple[int, int], mission_id: str):
        """Release preemption at a specific intersection."""
        ctrl = self.controllers.get(node_id)
        if ctrl:
            await ctrl.release_preemption(mission_id)

    async def release_all_for_mission(self, mission_id: str):
        """Release all preemptions for a mission across all controllers."""
        for ctrl in self.controllers.values():
            try:
                await ctrl.release_preemption(mission_id)
            except Exception:
                pass

    async def time_until_green(self, node_id: tuple[int, int], sim_time: float) -> float:
        ctrl = self.controllers.get(node_id)
        if ctrl is None:
            return 0.0
        return await ctrl.get_time_until_green(sim_time)

    async def healthcheck_all(self) -> dict[tuple[int, int], ControllerStatus]:
        """Health check all controllers."""
        results = {}
        for node_id, ctrl in self.controllers.items():
            try:
                results[node_id] = await ctrl.healthcheck()
            except Exception:
                results[node_id] = ControllerStatus.OFFLINE
        return results

    def get_stats(self) -> dict:
        """Aggregate statistics across all controllers."""
        statuses = {}
        for ctrl in self.controllers.values():
            s = ctrl.info.status.value
            statuses[s] = statuses.get(s, 0) + 1
        return {
            "total_controllers": len(self.controllers),
            "by_protocol": {k.value: v for k, v in self._protocol_stats.items()},
            "by_status": statuses,
        }
