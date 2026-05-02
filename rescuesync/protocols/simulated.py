"""
Simulated traffic controller — wraps the existing TrafficLightManager.

This is the controller used during demos and testing. It implements
the abstract TrafficController interface but delegates to the in-memory
traffic light simulation from Module 1.

No network I/O — everything happens in-process. This is the reference
implementation that all protocol controllers must match in behavior.
"""

from __future__ import annotations

from rescuesync.models.types import LightPhase, TrafficLightState
from rescuesync.protocols.base import (
    ControllerInfo,
    ControllerStatus,
    PhaseStatus,
    PreemptionRequest,
    PreemptionResponse,
    ProtocolType,
    TrafficController,
)


class SimulatedController(TrafficController):
    """
    In-memory simulated controller for a single intersection.
    Wraps a TrafficLightState from the existing simulation engine.
    """

    def __init__(self, node_id: tuple[int, int], light_state: TrafficLightState):
        info = ControllerInfo(
            node_id=node_id,
            protocol=ProtocolType.SIMULATED,
            status=ControllerStatus.ONLINE,
            manufacturer="RescueSync",
            model="SimController v1",
        )
        super().__init__(node_id, info)
        self._state = light_state
        self._connected = False

    # ── Phase queries ──────────────────────────────────────────────

    async def get_phase(self) -> PhaseStatus:
        return PhaseStatus(
            node_id=self.node_id,
            phase=self._state.phase,
            time_in_phase_s=self._state.time_in_phase_s,
            cycle_time_s=self._state.cycle_time_s,
            preempted=self._state.preempted,
            preempted_by=self._state.preempted_by,
        )

    async def get_time_until_green(self, sim_time: float) -> float:
        if self._state.phase == LightPhase.GREEN or self._state.preempted:
            return 0.0
        cycle_pos = (sim_time + self._state.offset_s) % self._state.cycle_time_s
        if cycle_pos < self._state.green_duration_s:
            return 0.0
        return self._state.cycle_time_s - cycle_pos

    # ── Preemption ─────────────────────────────────────────────────

    async def preempt(self, request: PreemptionRequest) -> PreemptionResponse:
        previous = self._state.phase
        was_preempted = self._state.preempted

        self._state.phase = LightPhase.GREEN
        self._state.preempted = True
        self._state.preempted_by = request.mission_id
        self.info.status = ControllerStatus.PREEMPTED

        changed = not (previous == LightPhase.GREEN and not was_preempted)
        return PreemptionResponse(
            success=True,
            node_id=self.node_id,
            previous_phase=previous,
            transition_time_s=0.0,  # instant in simulation
            message="Preempted (simulated)" if changed else "Already green",
        )

    async def release_preemption(self, mission_id: str) -> bool:
        if self._state.preempted_by == mission_id:
            self._state.preempted = False
            self._state.preempted_by = None
            self.info.status = ControllerStatus.ONLINE
            return True
        return False

    # ── Health ─────────────────────────────────────────────────────

    async def healthcheck(self) -> ControllerStatus:
        return ControllerStatus.ONLINE  # simulated = always healthy

    async def connect(self) -> bool:
        self._connected = True
        return True

    async def disconnect(self):
        self._connected = False
