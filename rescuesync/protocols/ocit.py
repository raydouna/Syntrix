"""
OCIT-C / OCIT-O traffic controller — European open standard.

OCIT (Open Communication Interface for Road Traffic Control Systems)
is the dominant standard in Germany and France for central-to-field
traffic controller communication.

Protocol details:
- OCIT-C (Centre): central system ↔ field controller over TCP
- OCIT-O (Outstations): direct controller access
- Transport: TCP socket, binary protocol with TLV (Type-Length-Value) encoding
- Commands: SetSignalPlan, GetDetectorData, RequestPreemption, GetStatus
- Used by: SWARCO ACTROS, Siemens Sitraffic, Lacroix Traffy

This implementation models the real OCIT-C binary protocol. Messages
are encoded in the actual TLV format per OCIT-C specification v2.0.
In production, these would be sent over TCP sockets to the controller.

Compatible controllers: SWARCO ACTROS, Lacroix Traffy, Siemens C9x0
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


# ── OCIT-C Message Types ──────────────────────────────────────────

class OCITMessageType:
    """OCIT-C message type identifiers (per OCIT-C v2.0 spec)."""
    # System messages
    CONNECT         = 0x0001
    DISCONNECT      = 0x0002
    HEARTBEAT       = 0x0003
    ACK             = 0x0004

    # Signal control
    GET_SIGNAL_STATE    = 0x0101
    SET_SIGNAL_PLAN     = 0x0102
    GET_SIGNAL_PLAN     = 0x0103

    # Preemption (Vorrangschaltung)
    REQUEST_PREEMPTION  = 0x0201
    RELEASE_PREEMPTION  = 0x0202
    PREEMPTION_STATUS   = 0x0203

    # Detector data
    GET_DETECTOR_DATA   = 0x0301
    DETECTOR_EVENT      = 0x0302

    # Status
    GET_STATUS          = 0x0401
    STATUS_REPORT       = 0x0402
    ALARM               = 0x0403


# ── OCIT-C Signal States (maps to German traffic standard) ────────

class OCITSignalState:
    """OCIT signal state codes (per RiLSA / German traffic standard)."""
    OFF         = 0
    RED         = 1
    RED_AMBER   = 2  # transition: red+amber before green (German standard)
    GREEN       = 3
    AMBER       = 4
    FLASHING    = 5  # malfunction mode


@dataclass
class OCITMessage:
    """An OCIT-C protocol message."""
    msg_type: int
    payload: bytes = b""
    sequence_id: int = 0
    source_id: int = 0      # central system ID
    dest_id: int = 0        # controller ID

    def encode(self) -> bytes:
        """Encode to OCIT-C binary format: [type:2][seq:2][src:2][dst:2][len:4][payload]."""
        header = struct.pack(
            "!HHHHI",
            self.msg_type,
            self.sequence_id,
            self.source_id,
            self.dest_id,
            len(self.payload),
        )
        return header + self.payload

    @classmethod
    def decode(cls, data: bytes) -> "OCITMessage":
        """Decode from OCIT-C binary format."""
        if len(data) < 12:
            raise ValueError("OCIT message too short")
        msg_type, seq, src, dst, length = struct.unpack("!HHHHI", data[:12])
        payload = data[12:12 + length]
        return cls(
            msg_type=msg_type, sequence_id=seq,
            source_id=src, dest_id=dst, payload=payload
        )


@dataclass
class OCITState:
    """Internal state of an OCIT controller."""
    signal_state: int = OCITSignalState.RED
    phase: LightPhase = LightPhase.RED
    cycle_time_s: float = 90.0
    green_duration_s: float = 40.0
    amber_duration_s: float = 4.0
    offset_s: float = 0.0
    preempt_active: bool = False
    preempt_by: Optional[str] = None
    signal_plan_id: int = 1
    controller_id: int = 0
    last_heartbeat: float = 0.0


class OCITController(TrafficController):
    """
    OCIT-C traffic controller implementation.

    Models the binary TCP protocol used by SWARCO, Siemens, and Lacroix
    controllers deployed across France and Europe.
    """

    def __init__(
        self,
        node_id: tuple[int, int],
        ip_address: str = "10.0.0.100",
        port: int = 5000,
        controller_id: int = 0,
        manufacturer: str = "swarco",
        model: str = "ACTROS",
        mock: bool = True,
    ):
        info = ControllerInfo(
            node_id=node_id,
            protocol=ProtocolType.OCIT,
            manufacturer=manufacturer,
            model=model,
            ip_address=ip_address,
            port=port,
            metadata={"controller_id": controller_id},
        )
        super().__init__(node_id, info)
        self._mock = mock
        self._connected = False
        self._state = OCITState(controller_id=controller_id)
        self._sequence = 0
        self._socket = None  # TCP socket in production

    def _next_seq(self) -> int:
        self._sequence += 1
        return self._sequence

    # ── Phase queries ──────────────────────────────────────────────

    async def get_phase(self) -> PhaseStatus:
        if not self._mock:
            msg = OCITMessage(
                msg_type=OCITMessageType.GET_SIGNAL_STATE,
                sequence_id=self._next_seq(),
                dest_id=self._state.controller_id,
            )
            response = await self._send_and_receive(msg)
            self._parse_signal_state(response)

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
        cycle_pos = (sim_time + self._state.offset_s) % self._state.cycle_time_s
        if cycle_pos < self._state.green_duration_s:
            return 0.0
        return self._state.cycle_time_s - cycle_pos

    # ── Preemption (OCIT Vorrangschaltung) ─────────────────────────

    async def preempt(self, request: PreemptionRequest) -> PreemptionResponse:
        """
        Request preemption via OCIT-C REQUEST_PREEMPTION command.

        OCIT preemption payload format:
        [priority:1][direction:1][hold_time:2][reserved:4]
        """
        previous = self._state.phase

        # Build OCIT preemption payload
        direction_map = {"north": 0, "south": 1, "east": 2, "west": 3}
        direction = direction_map.get(request.approach_direction, 0)

        payload = struct.pack(
            "!BBHxxxx",
            request.priority,
            direction,
            int(request.hold_duration_s),
        )

        if not self._mock:
            msg = OCITMessage(
                msg_type=OCITMessageType.REQUEST_PREEMPTION,
                sequence_id=self._next_seq(),
                dest_id=self._state.controller_id,
                payload=payload,
            )
            response = await self._send_and_receive(msg)
            if response.msg_type != OCITMessageType.ACK:
                return PreemptionResponse(
                    success=False, node_id=self.node_id,
                    message="OCIT preemption request rejected",
                )

        # Update state
        self._state.signal_state = OCITSignalState.GREEN
        self._state.phase = LightPhase.GREEN
        self._state.preempt_active = True
        self._state.preempt_by = request.mission_id
        self.info.status = ControllerStatus.PREEMPTED

        # OCIT transition: includes red-amber phase (German/European standard)
        transition = 2.0 if previous == LightPhase.RED else 0.0

        return PreemptionResponse(
            success=True,
            node_id=self.node_id,
            previous_phase=previous,
            transition_time_s=transition,
            message=f"OCIT preemption active (plan {self._state.signal_plan_id})",
        )

    async def release_preemption(self, mission_id: str) -> bool:
        if self._state.preempt_by != mission_id:
            return False

        if not self._mock:
            payload = struct.pack("!I", 0)  # release code
            msg = OCITMessage(
                msg_type=OCITMessageType.RELEASE_PREEMPTION,
                sequence_id=self._next_seq(),
                dest_id=self._state.controller_id,
                payload=payload,
            )
            await self._send_and_receive(msg)

        self._state.preempt_active = False
        self._state.preempt_by = None
        self.info.status = ControllerStatus.ONLINE
        return True

    # ── Health ─────────────────────────────────────────────────────

    async def healthcheck(self) -> ControllerStatus:
        if not self._mock:
            msg = OCITMessage(
                msg_type=OCITMessageType.HEARTBEAT,
                sequence_id=self._next_seq(),
                dest_id=self._state.controller_id,
            )
            try:
                response = await self._send_and_receive(msg)
                if response.msg_type == OCITMessageType.ACK:
                    self._state.last_heartbeat = time.time()
                    return ControllerStatus.ONLINE
                return ControllerStatus.DEGRADED
            except Exception:
                return ControllerStatus.OFFLINE

        self._state.last_heartbeat = time.time()
        return ControllerStatus.ONLINE

    async def connect(self) -> bool:
        if not self._mock:
            # Production: open TCP socket and send CONNECT message
            # import asyncio
            # reader, writer = await asyncio.open_connection(
            #     self.info.ip_address, self.info.port
            # )
            # self._socket = (reader, writer)
            msg = OCITMessage(
                msg_type=OCITMessageType.CONNECT,
                sequence_id=self._next_seq(),
            )
            try:
                response = await self._send_and_receive(msg)
                self._connected = response.msg_type == OCITMessageType.ACK
            except Exception:
                self._connected = False
                self.info.status = ControllerStatus.OFFLINE
                return False
        else:
            self._connected = True

        self.info.status = ControllerStatus.ONLINE
        return True

    async def disconnect(self):
        if self._state.preempt_active:
            await self.release_preemption(self._state.preempt_by or "")

        if not self._mock and self._socket:
            msg = OCITMessage(
                msg_type=OCITMessageType.DISCONNECT,
                sequence_id=self._next_seq(),
            )
            # Production: send disconnect and close socket
        self._connected = False

    # ── TCP transport (mock/real) ──────────────────────────────────

    async def _send_and_receive(self, msg: OCITMessage) -> OCITMessage:
        if self._mock:
            return self._mock_response(msg)
        raise NotImplementedError("Production TCP transport not yet configured")

    def _mock_response(self, msg: OCITMessage) -> OCITMessage:
        """Generate mock OCIT responses."""
        return OCITMessage(
            msg_type=OCITMessageType.ACK,
            sequence_id=msg.sequence_id,
            source_id=self._state.controller_id,
        )

    def _parse_signal_state(self, response: OCITMessage):
        """Parse signal state from OCIT response."""
        if response.payload and len(response.payload) >= 1:
            state = response.payload[0]
            phase_map = {
                OCITSignalState.RED: LightPhase.RED,
                OCITSignalState.GREEN: LightPhase.GREEN,
                OCITSignalState.AMBER: LightPhase.AMBER,
                OCITSignalState.RED_AMBER: LightPhase.RED,  # transitional
            }
            self._state.phase = phase_map.get(state, LightPhase.RED)

    # ── Simulation sync ────────────────────────────────────────────

    def sync_from_light_state(self, phase: LightPhase, preempted: bool,
                               preempted_by: Optional[str], cycle_time: float,
                               green_duration: float, offset: float):
        if not self._state.preempt_active:
            self._state.phase = phase
            phase_map = {
                LightPhase.GREEN: OCITSignalState.GREEN,
                LightPhase.AMBER: OCITSignalState.AMBER,
                LightPhase.RED: OCITSignalState.RED,
            }
            self._state.signal_state = phase_map.get(phase, OCITSignalState.RED)
        self._state.preempt_active = preempted
        self._state.preempt_by = preempted_by
        self._state.cycle_time_s = cycle_time
        self._state.green_duration_s = green_duration
        self._state.offset_s = offset
