"""
NTCIP 1202 traffic controller — SNMP-based signal control protocol.

NTCIP (National Transportation Communications for ITS Protocol) 1202
is the US/international standard for actuated traffic signal controllers.

Protocol details:
- Transport: SNMP v1/v2c/v3 over UDP (port 161)
- Data model: ASN.1 MIB (Management Information Base)
- Key OIDs for preemption:
  * phaseStatusGroupPhaseStatus  — current phase state
  * preemptControl              — activate/deactivate preemption
  * preemptDuration             — how long to hold
  * phaseControlGroupPhaseOmit  — skip phases during preemption

This implementation models the real SNMP interaction. In production,
it would use pysnmp to send actual SNMP SET/GET requests to the
controller hardware. Currently uses a mock transport for development.

Compatible controllers: Siemens SCOOT, Yunex Traffic, Econolite ASC/3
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


# ── NTCIP 1202 OID definitions ────────────────────────────────────

# Base OID: 1.3.6.1.4.1.1206.4.2.1 (NTCIP 1202 root)
NTCIP_BASE_OID = "1.3.6.1.4.1.1206.4.2.1"

# Phase status group
OID_PHASE_STATUS_REDS     = f"{NTCIP_BASE_OID}.1.4.1.4"   # phaseStatusGroupReds
OID_PHASE_STATUS_YELLOWS  = f"{NTCIP_BASE_OID}.1.4.1.3"   # phaseStatusGroupYellows
OID_PHASE_STATUS_GREENS   = f"{NTCIP_BASE_OID}.1.4.1.2"   # phaseStatusGroupGreens

# Preempt control group
OID_PREEMPT_CONTROL       = f"{NTCIP_BASE_OID}.6.1.1.2"   # preemptControlState
OID_PREEMPT_LINK          = f"{NTCIP_BASE_OID}.6.1.1.3"   # preemptControlLink
OID_PREEMPT_DELAY         = f"{NTCIP_BASE_OID}.6.1.1.4"   # preemptControlDelay

# Phase timing
OID_PHASE_MIN_GREEN       = f"{NTCIP_BASE_OID}.1.2.1.4"   # phaseMinimumGreen
OID_PHASE_MAX_GREEN       = f"{NTCIP_BASE_OID}.1.2.1.8"   # phaseMaximumGreen
OID_PHASE_YELLOW          = f"{NTCIP_BASE_OID}.1.2.1.10"  # phaseYellowChange

# Unit status
OID_UNIT_FLASH_STATUS     = f"{NTCIP_BASE_OID}.6.4.1"     # unitFlashStatus
OID_UNIT_ALARM_STATUS     = f"{NTCIP_BASE_OID}.6.5.1"     # unitAlarmStatus


@dataclass
class SNMPMessage:
    """Represents an SNMP PDU for NTCIP communication."""
    oid: str
    value: Any = None
    operation: str = "GET"  # GET, SET, GETNEXT
    community: str = "public"
    version: int = 2        # SNMP v2c


@dataclass
class NTCIPState:
    """Internal state tracking for an NTCIP controller."""
    phase: LightPhase = LightPhase.RED
    phase_bitmap: int = 0       # NTCIP uses bitmaps for phase status
    cycle_time_s: float = 90.0
    green_duration_s: float = 40.0
    amber_duration_s: float = 4.0
    preempt_active: bool = False
    preempt_channel: int = 0    # 1-6 for NTCIP preempt channels
    preempt_by: Optional[str] = None
    last_update: float = 0.0
    offset_s: float = 0.0


class NTCIPController(TrafficController):
    """
    NTCIP 1202 traffic controller implementation.

    In production mode, sends real SNMP requests.
    In development mode, simulates the protocol behavior locally.
    """

    def __init__(
        self,
        node_id: tuple[int, int],
        ip_address: str = "192.168.1.100",
        port: int = 161,
        community: str = "public",
        manufacturer: str = "generic",
        mock: bool = True,
    ):
        info = ControllerInfo(
            node_id=node_id,
            protocol=ProtocolType.NTCIP,
            manufacturer=manufacturer,
            ip_address=ip_address,
            port=port,
            metadata={"community": community, "snmp_version": 2},
        )
        super().__init__(node_id, info)
        self._community = community
        self._mock = mock
        self._connected = False
        self._state = NTCIPState()
        self._preempt_channels: dict[int, str] = {}  # channel -> mission_id
        self._next_channel = 1

    # ── Phase queries ──────────────────────────────────────────────

    async def get_phase(self) -> PhaseStatus:
        if not self._mock:
            # Production: query the actual controller via SNMP GET
            greens = await self._snmp_get(OID_PHASE_STATUS_GREENS)
            yellows = await self._snmp_get(OID_PHASE_STATUS_YELLOWS)
            reds = await self._snmp_get(OID_PHASE_STATUS_REDS)
            self._state.phase = self._decode_phase_bitmap(greens, yellows, reds)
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

    # ── Preemption (NTCIP 1202 Chapter 6 — Preempt Control) ──────

    async def preempt(self, request: PreemptionRequest) -> PreemptionResponse:
        """
        Activate preemption via NTCIP preempt control objects.

        NTCIP 1202 supports up to 6 preemption channels. Each channel can
        be activated independently. Priority preemption (P1) uses channels
        1-2, standard (P2) uses channels 3-6.
        """
        previous = self._state.phase

        # Allocate a preemption channel
        if request.priority == 1:
            channel = 1 if 1 not in self._preempt_channels else 2
        else:
            channel = next(
                (c for c in range(3, 7) if c not in self._preempt_channels), 6
            )

        if not self._mock:
            # Production: send SNMP SET to activate preemption
            await self._snmp_set(f"{OID_PREEMPT_CONTROL}.{channel}", 1)  # activate
            await self._snmp_set(f"{OID_PREEMPT_LINK}.{channel}", 1)    # link to phase 1
            await self._snmp_set(f"{OID_PREEMPT_DELAY}.{channel}", 0)   # no delay

        # Update internal state
        self._state.phase = LightPhase.GREEN
        self._state.preempt_active = True
        self._state.preempt_channel = channel
        self._state.preempt_by = request.mission_id
        self._preempt_channels[channel] = request.mission_id
        self.info.status = ControllerStatus.PREEMPTED

        # NTCIP transition time: amber clearance + all-red before preempt green
        transition = self._state.amber_duration_s + 1.0 if previous != LightPhase.GREEN else 0.0

        return PreemptionResponse(
            success=True,
            node_id=self.node_id,
            previous_phase=previous,
            transition_time_s=transition,
            message=f"NTCIP preempt channel {channel} activated",
        )

    async def release_preemption(self, mission_id: str) -> bool:
        # Find which channel this mission uses
        channel = None
        for ch, mid in self._preempt_channels.items():
            if mid == mission_id:
                channel = ch
                break

        if channel is None:
            return False

        if not self._mock:
            await self._snmp_set(f"{OID_PREEMPT_CONTROL}.{channel}", 0)  # deactivate

        del self._preempt_channels[channel]

        if not self._preempt_channels:
            self._state.preempt_active = False
            self._state.preempt_by = None
            self._state.preempt_channel = 0
            self.info.status = ControllerStatus.ONLINE

        return True

    # ── Health ─────────────────────────────────────────────────────

    async def healthcheck(self) -> ControllerStatus:
        if not self._mock:
            try:
                flash = await self._snmp_get(OID_UNIT_FLASH_STATUS)
                alarm = await self._snmp_get(OID_UNIT_ALARM_STATUS)
                if flash and int(flash) > 0:
                    return ControllerStatus.DEGRADED
                if alarm and int(alarm) > 0:
                    return ControllerStatus.DEGRADED
            except Exception:
                return ControllerStatus.OFFLINE

        self.info.last_heartbeat_s = time.time()
        return ControllerStatus.ONLINE

    async def connect(self) -> bool:
        if not self._mock:
            # Production: verify SNMP connectivity with a GET on unit status
            try:
                result = await self._snmp_get(OID_UNIT_FLASH_STATUS)
                self._connected = result is not None
            except Exception:
                self._connected = False
                self.info.status = ControllerStatus.OFFLINE
                return False
        else:
            self._connected = True

        self.info.status = ControllerStatus.ONLINE
        return True

    async def disconnect(self):
        # Release all active preemptions before disconnecting
        for channel in list(self._preempt_channels.keys()):
            if not self._mock:
                await self._snmp_set(f"{OID_PREEMPT_CONTROL}.{channel}", 0)
        self._preempt_channels.clear()
        self._state.preempt_active = False
        self._connected = False

    # ── SNMP transport layer (mock/real) ───────────────────────────

    async def _snmp_get(self, oid: str) -> Any:
        """Send SNMP GET request."""
        if self._mock:
            return self._mock_snmp_get(oid)
        # Production: use pysnmp
        # from pysnmp.hlapi.asyncio import get_cmd, SnmpEngine, CommunityData, ...
        # errorIndication, errorStatus, errorIndex, varBinds = await get_cmd(...)
        raise NotImplementedError("Production SNMP not yet configured")

    async def _snmp_set(self, oid: str, value: Any) -> bool:
        """Send SNMP SET request."""
        if self._mock:
            return self._mock_snmp_set(oid, value)
        raise NotImplementedError("Production SNMP not yet configured")

    def _mock_snmp_get(self, oid: str) -> Any:
        """Mock SNMP GET for development."""
        if OID_PHASE_STATUS_GREENS in oid:
            return 1 if self._state.phase == LightPhase.GREEN else 0
        if OID_PHASE_STATUS_YELLOWS in oid:
            return 1 if self._state.phase == LightPhase.AMBER else 0
        if OID_PHASE_STATUS_REDS in oid:
            return 1 if self._state.phase == LightPhase.RED else 0
        if OID_UNIT_FLASH_STATUS in oid:
            return 0
        if OID_UNIT_ALARM_STATUS in oid:
            return 0
        return None

    def _mock_snmp_set(self, oid: str, value: Any) -> bool:
        """Mock SNMP SET for development."""
        return True

    def _decode_phase_bitmap(self, greens, yellows, reds) -> LightPhase:
        """Decode NTCIP phase status bitmaps to our LightPhase."""
        if greens and int(greens) > 0:
            return LightPhase.GREEN
        if yellows and int(yellows) > 0:
            return LightPhase.AMBER
        return LightPhase.RED

    # ── Simulation sync ────────────────────────────────────────────

    def sync_from_light_state(self, phase: LightPhase, preempted: bool,
                               preempted_by: Optional[str], cycle_time: float,
                               green_duration: float, offset: float):
        """Sync internal state from the simulation engine (for mock mode)."""
        if not self._state.preempt_active:  # don't overwrite active preemption
            self._state.phase = phase
        self._state.preempt_active = preempted
        self._state.preempt_by = preempted_by
        self._state.cycle_time_s = cycle_time
        self._state.green_duration_s = green_duration
        self._state.offset_s = offset
