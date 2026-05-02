"""
ETSI SPAT-EM (Signal Phase And Timing) traffic controller — V2X protocol.

SPAT-EM is the European V2X standard for broadcasting traffic signal
information to connected vehicles. Part of the ETSI ITS-G5 / C-V2X
framework, it enables vehicles to know upcoming signal phases.

Protocol details:
- Transport: UDP broadcast (port 2007) or GeoNetworking (ITS-G5)
- Encoding: ASN.1 UPER (Unaligned Packed Encoding Rules)
- Message pair: SPAT (signal timing) + MAP (intersection geometry)
- Broadcast rate: 10 Hz (100ms intervals)
- Standard: ETSI TS 103 301, SAE J2735

In France, SPAT-EM is being deployed on major corridors for emergency
vehicle preemption (projet "Corridor d'urgence intelligent").

Compatible: All C-ITS roadside units (RSUs), SWARCO ITC-2, Yunex V2X

This implementation generates real ASN.1-structured SPAT messages
(encoded as Python dicts matching the ASN.1 schema). In production,
these would be UPER-encoded and broadcast via UDP or ITS-G5.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from rescuesync.models.types import LightPhase
from rescuesync.protocols.base import (
    ControllerInfo,
    ControllerStatus,
    PhaseStatus,
    PreemptionRequest,
    PreemptionResponse,
    ProtocolType,
    TrafficController,
)


# ── SPAT-EM Signal State (per SAE J2735 / ETSI TS 103 301) ───────

class SPATMovementPhaseState:
    """Movement phase states per SAE J2735 Table 64."""
    UNAVAILABLE               = 0
    DARK                      = 1
    STOP_THEN_PROCEED         = 2  # flashing red
    STOP_AND_REMAIN           = 3  # solid red
    PRE_MOVEMENT              = 4  # red+amber (European)
    PERMISSIVE_GREEN          = 5
    PROTECTED_GREEN           = 6
    PERMISSIVE_YELLOW         = 7
    PROTECTED_YELLOW          = 8
    FLASHING_YELLOW           = 9
    FLASHING_RED              = 10
    CAUTION_CONFLICTING       = 11


# ── SPAT Message Structure (ASN.1 schema as Python) ──────────────

@dataclass
class SPATIntersectionState:
    """SPAT intersection state — one per intersection in the SPAT message."""
    intersection_id: int
    revision: int = 0
    status: int = 0                     # IntersectionStatusObject bitmap
    moy: int = 0                        # minute of the year
    timestamp: int = 0                  # millisecond within the minute
    states: list[dict] = field(default_factory=list)  # MovementState list
    priority: Optional[dict] = None     # SignalRequestPackage (for preemption)


@dataclass
class SPATMessage:
    """
    Complete SPAT message per ETSI TS 103 301 / SAE J2735.

    Structure:
    {
        "msgID": 19,  -- SPAT message ID in J2735
        "msgCnt": <counter>,
        "timeStamp": <MinuteOfTheYear>,
        "intersections": [SPATIntersectionState, ...]
    }
    """
    msg_count: int = 0
    timestamp_moy: int = 0
    intersections: list[SPATIntersectionState] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Convert to ASN.1-compatible dictionary for encoding."""
        return {
            "msgID": 19,
            "msgCnt": self.msg_count % 128,
            "timeStamp": self.timestamp_moy,
            "intersections": [
                {
                    "id": {"region": 250, "id": ix.intersection_id},  # 250 = France
                    "revision": ix.revision,
                    "status": ix.status,
                    "moy": ix.moy,
                    "timeStamp": ix.timestamp,
                    "states": ix.states,
                    **({"priority": ix.priority} if ix.priority else {}),
                }
                for ix in self.intersections
            ],
        }

    def encode_placeholder(self) -> bytes:
        """
        Placeholder for UPER encoding.
        In production, use asn1tools or similar to UPER-encode the message.
        For now, returns a simplified binary representation.
        """
        # Simplified binary: [msgID:1][cnt:1][timestamp:4][num_intersections:2]
        data = struct.pack(
            "!BBIH",
            19,  # SPAT message ID
            self.msg_count % 128,
            self.timestamp_moy,
            len(self.intersections),
        )
        for ix in self.intersections:
            # [intersection_id:2][status:1][num_states:1]
            data += struct.pack("!HBB", ix.intersection_id, ix.status, len(ix.states))
        return data


@dataclass
class SRMMessage:
    """
    Signal Request Message (SRM) — sent by emergency vehicle to request preemption.

    Per SAE J2735 / ETSI TS 103 301, an SRM contains:
    - requestor info (vehicle ID, type, priority)
    - intersection ID
    - requested action (preempt, priority extension)
    """
    request_id: int = 0
    intersection_id: int = 0
    requestor_id: str = ""
    requestor_type: int = 2       # 2 = emergency vehicle
    priority_level: int = 0       # 0-7, higher = more urgent
    requested_action: int = 1     # 1 = preemption, 2 = priority
    duration_s: float = 10.0
    approach_lane: int = 0

    def to_dict(self) -> dict:
        return {
            "msgID": 20,  # SRM message ID
            "requestID": self.request_id,
            "requests": [{
                "request": {
                    "id": {"region": 250, "id": self.intersection_id},
                    "requestID": self.request_id,
                    "requestType": self.requested_action,
                    "inBoundLane": {"lane": self.approach_lane},
                },
                "duration": int(self.duration_s * 10),  # in tenths of second
            }],
            "requestor": {
                "id": self.requestor_id,
                "type": {"role": "emergency" if self.requestor_type == 2 else "basicVehicle"},
            },
        }


@dataclass
class SPATState:
    """Internal state for SPAT controller."""
    phase: LightPhase = LightPhase.RED
    movement_state: int = SPATMovementPhaseState.STOP_AND_REMAIN
    cycle_time_s: float = 90.0
    green_duration_s: float = 40.0
    amber_duration_s: float = 4.0
    offset_s: float = 0.0
    min_end_time_s: float = 0.0  # when current phase ends (SPAT timing field)
    max_end_time_s: float = 0.0
    preempt_active: bool = False
    preempt_by: Optional[str] = None
    intersection_id: int = 0
    broadcast_count: int = 0


class SPATController(TrafficController):
    """
    ETSI SPAT-EM traffic controller implementation.

    Generates SPAT messages for V2X broadcast and accepts SRM (Signal
    Request Messages) for emergency preemption. This is the most modern
    protocol — used in France's connected corridor projects.
    """

    def __init__(
        self,
        node_id: tuple[int, int],
        ip_address: str = "239.0.0.1",      # multicast group
        port: int = 2007,                     # standard SPAT port
        intersection_id: int = 0,
        manufacturer: str = "swarco",
        model: str = "ITC-2",
        mock: bool = True,
    ):
        info = ControllerInfo(
            node_id=node_id,
            protocol=ProtocolType.SPAT,
            manufacturer=manufacturer,
            model=model,
            ip_address=ip_address,
            port=port,
            metadata={"intersection_id": intersection_id, "broadcast_rate_hz": 10},
        )
        super().__init__(node_id, info)
        self._mock = mock
        self._connected = False
        self._state = SPATState(intersection_id=intersection_id)
        self._srm_queue: list[SRMMessage] = []

    # ── Phase queries ──────────────────────────────────────────────

    async def get_phase(self) -> PhaseStatus:
        if not self._mock:
            # Production: listen for next SPAT broadcast on multicast
            spat = await self._receive_spat()
            self._parse_spat(spat)

        return PhaseStatus(
            node_id=self.node_id,
            phase=self._state.phase,
            cycle_time_s=self._state.cycle_time_s,
            preempted=self._state.preempt_active,
            preempted_by=self._state.preempt_by,
        )

    async def get_time_until_green(self, sim_time: float) -> float:
        if self._state.phase == LightPhase.GREEN or self._state.preempt_active:
            return 0.0
        # SPAT provides min/max end times for current phase
        if self._state.min_end_time_s > sim_time:
            return self._state.min_end_time_s - sim_time
        cycle_pos = (sim_time + self._state.offset_s) % self._state.cycle_time_s
        if cycle_pos < self._state.green_duration_s:
            return 0.0
        return self._state.cycle_time_s - cycle_pos

    # ── Preemption via SRM (Signal Request Message) ────────────────

    async def preempt(self, request: PreemptionRequest) -> PreemptionResponse:
        """
        Send an SRM (Signal Request Message) to request preemption.

        In V2X, the vehicle broadcasts an SRM, and the RSU/controller
        processes it and grants preemption via the next SPAT broadcast.
        """
        previous = self._state.phase

        # Build SRM
        srm = SRMMessage(
            request_id=self._state.broadcast_count,
            intersection_id=self._state.intersection_id,
            requestor_id=request.mission_id,
            requestor_type=2,  # emergency
            priority_level=7 if request.priority == 1 else 4,
            requested_action=1,  # preemption
            duration_s=request.hold_duration_s,
        )

        if not self._mock:
            # Production: broadcast SRM via UDP
            await self._send_srm(srm)
            # Wait for SSM (Signal Status Message) confirmation
            # ssm = await self._receive_ssm()

        # Update state (in mock mode, preemption is always granted)
        self._state.phase = LightPhase.GREEN
        self._state.movement_state = SPATMovementPhaseState.PROTECTED_GREEN
        self._state.preempt_active = True
        self._state.preempt_by = request.mission_id
        self.info.status = ControllerStatus.PREEMPTED

        # V2X transition includes safety clearance
        transition = 2.5 if previous != LightPhase.GREEN else 0.0

        return PreemptionResponse(
            success=True,
            node_id=self.node_id,
            previous_phase=previous,
            transition_time_s=transition,
            message=f"SPAT preemption granted via SRM (priority {srm.priority_level})",
        )

    async def release_preemption(self, mission_id: str) -> bool:
        if self._state.preempt_by != mission_id:
            return False

        # Send SRM with cancel
        if not self._mock:
            cancel_srm = SRMMessage(
                request_id=self._state.broadcast_count,
                intersection_id=self._state.intersection_id,
                requestor_id=mission_id,
                requested_action=0,  # cancel
            )
            await self._send_srm(cancel_srm)

        self._state.preempt_active = False
        self._state.preempt_by = None
        self._state.movement_state = SPATMovementPhaseState.STOP_AND_REMAIN
        self.info.status = ControllerStatus.ONLINE
        return True

    # ── SPAT broadcast generation ──────────────────────────────────

    def generate_spat_message(self, sim_time: float) -> SPATMessage:
        """
        Generate a SPAT message for broadcast.
        Called at 10 Hz in production for V2X broadcast.
        """
        self._state.broadcast_count += 1

        # Calculate timing predictions
        cycle_pos = (sim_time + self._state.offset_s) % self._state.cycle_time_s
        if self._state.phase == LightPhase.GREEN:
            min_end = sim_time + (self._state.green_duration_s - cycle_pos)
            max_end = min_end + 5.0  # max extension
        elif self._state.phase == LightPhase.AMBER:
            min_end = sim_time + self._state.amber_duration_s
            max_end = min_end
        else:
            remaining_red = self._state.cycle_time_s - cycle_pos
            min_end = sim_time + remaining_red
            max_end = min_end

        self._state.min_end_time_s = min_end
        self._state.max_end_time_s = max_end

        # Build movement states list
        movement_state = {
            "signalGroup": 1,
            "state-time-speed": [{
                "eventState": self._state.movement_state,
                "timing": {
                    "minEndTime": int(min_end * 10) % 36000,  # tenths of second
                    "maxEndTime": int(max_end * 10) % 36000,
                },
            }],
        }

        intersection_state = SPATIntersectionState(
            intersection_id=self._state.intersection_id,
            revision=self._state.broadcast_count,
            states=[movement_state],
        )

        # Add priority status if preemption is active
        if self._state.preempt_active:
            intersection_state.priority = {
                "priorityRequestType": 1,  # preemption
                "state": "processing",
            }

        moy = int(sim_time / 60) % 527040  # minutes in a year
        return SPATMessage(
            msg_count=self._state.broadcast_count,
            timestamp_moy=moy,
            intersections=[intersection_state],
        )

    # ── Health ─────────────────────────────────────────────────────

    async def healthcheck(self) -> ControllerStatus:
        if not self._mock:
            try:
                spat = await self._receive_spat()
                if spat:
                    return ControllerStatus.ONLINE
                return ControllerStatus.DEGRADED
            except Exception:
                return ControllerStatus.OFFLINE
        return ControllerStatus.ONLINE

    async def connect(self) -> bool:
        if not self._mock:
            # Production: join multicast group for SPAT reception
            # import socket
            # sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            # sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            # sock.bind(('', self.info.port))
            # mreq = struct.pack("4sl", socket.inet_aton(self.info.ip_address), socket.INADDR_ANY)
            # sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            pass

        self._connected = True
        self.info.status = ControllerStatus.ONLINE
        return True

    async def disconnect(self):
        if self._state.preempt_active:
            await self.release_preemption(self._state.preempt_by or "")
        self._connected = False

    # ── V2X transport (mock/real) ──────────────────────────────────

    async def _send_srm(self, srm: SRMMessage):
        """Send SRM via UDP broadcast."""
        if self._mock:
            return
        raise NotImplementedError("Production V2X transport not yet configured")

    async def _receive_spat(self) -> Optional[dict]:
        """Receive next SPAT message from multicast."""
        if self._mock:
            return None
        raise NotImplementedError("Production V2X transport not yet configured")

    def _parse_spat(self, spat_data: Optional[dict]):
        """Parse received SPAT message and update state."""
        if spat_data is None:
            return
        # Production: decode ASN.1 UPER and extract phase/timing

    # ── Simulation sync ────────────────────────────────────────────

    def sync_from_light_state(self, phase: LightPhase, preempted: bool,
                               preempted_by: Optional[str], cycle_time: float,
                               green_duration: float, offset: float):
        if not self._state.preempt_active:
            self._state.phase = phase
            phase_to_movement = {
                LightPhase.GREEN: SPATMovementPhaseState.PROTECTED_GREEN,
                LightPhase.AMBER: SPATMovementPhaseState.PROTECTED_YELLOW,
                LightPhase.RED: SPATMovementPhaseState.STOP_AND_REMAIN,
            }
            self._state.movement_state = phase_to_movement.get(
                phase, SPATMovementPhaseState.STOP_AND_REMAIN
            )
        self._state.preempt_active = preempted
        self._state.preempt_by = preempted_by
        self._state.cycle_time_s = cycle_time
        self._state.green_duration_s = green_duration
        self._state.offset_s = offset
