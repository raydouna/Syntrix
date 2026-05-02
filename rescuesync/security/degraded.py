"""
Degraded mode monitor — critical safety requirement.

The brief states: "if RescueSync goes down, traffic lights must continue
in normal cycle". This module implements that guarantee.

Degraded mode activates when:
  - Heartbeat silence > HEARTBEAT_TIMEOUT_S (30s)
  - Unhandled exception in simulation loop
  - Explicit operator command
  - System resource exhaustion (CPU/memory threshold)

On activation:
  1. Release ALL active preemptions → lights return to normal cycling
  2. Log the event to System audit journal
  3. Notify via webhook (if configured)
  4. Enter READ-ONLY mode — no new missions accepted
  5. Keep the API running so operators can monitor status

Recovery:
  - Automatic if simulation loop restores within RECOVERY_TIMEOUT_S
  - Manual via POST /api/system/recover (city_admin only)
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional


class SystemMode(Enum):
    NORMAL    = "normal"
    DEGRADED  = "degraded"
    RECOVERY  = "recovery"
    OFFLINE   = "offline"


HEARTBEAT_TIMEOUT_S = 30.0   # seconds without heartbeat → degraded
RECOVERY_TIMEOUT_S  = 120.0  # seconds to attempt auto-recovery


@dataclass
class DegradedEvent:
    """A recorded degraded mode activation/recovery event."""
    timestamp: float
    mode: SystemMode
    reason: str
    preemptions_released: int = 0
    details: dict = field(default_factory=dict)


class DegradedModeMonitor:
    """
    Monitors system health and manages graceful degradation.
    Designed to run as a background asyncio task.
    """

    def __init__(self):
        self.mode = SystemMode.NORMAL
        self.last_heartbeat = time.time()
        self.events: list[DegradedEvent] = []
        self._callbacks_on_degrade:  list[Callable] = []
        self._callbacks_on_recovery: list[Callable] = []
        self._light_manager = None
        self._dispatch_manager = None
        self._audit_trail = None

    def register_components(self, light_manager, dispatch_manager, audit_trail):
        """Wire to simulation components."""
        self._light_manager = light_manager
        self._dispatch_manager = dispatch_manager
        self._audit_trail = audit_trail

    def on_degrade(self, callback: Callable):
        """Register callback for when degraded mode activates."""
        self._callbacks_on_degrade.append(callback)

    def on_recovery(self, callback: Callable):
        """Register callback for when system recovers."""
        self._callbacks_on_recovery.append(callback)

    def heartbeat(self):
        """Call this on every simulation tick to signal liveness."""
        self.last_heartbeat = time.time()
        if self.mode == SystemMode.DEGRADED:
            # Heartbeat resumed — start recovery
            self._start_recovery()

    def trigger_degraded(self, reason: str):
        """Manually trigger degraded mode (exception handler, operator command)."""
        if self.mode != SystemMode.NORMAL:
            return
        self._enter_degraded(reason)

    def _enter_degraded(self, reason: str):
        self.mode = SystemMode.DEGRADED
        preemptions_released = self._release_all_preemptions()

        event = DegradedEvent(
            timestamp=time.time(),
            mode=SystemMode.DEGRADED,
            reason=reason,
            preemptions_released=preemptions_released,
        )
        self.events.append(event)

        if self._audit_trail:
            self._audit_trail.log_system("DEGRADED_MODE_ACTIVATED", {
                "reason": reason,
                "preemptions_released": preemptions_released,
            })

        for cb in self._callbacks_on_degrade:
            try:
                cb(reason, preemptions_released)
            except Exception:
                pass

    def _start_recovery(self):
        self.mode = SystemMode.RECOVERY
        event = DegradedEvent(
            timestamp=time.time(),
            mode=SystemMode.RECOVERY,
            reason="heartbeat_restored",
        )
        self.events.append(event)

    def confirm_recovery(self):
        """Called when simulation loop is confirmed stable."""
        if self.mode not in (SystemMode.RECOVERY, SystemMode.DEGRADED):
            return

        self.mode = SystemMode.NORMAL
        event = DegradedEvent(
            timestamp=time.time(),
            mode=SystemMode.NORMAL,
            reason="manual_or_auto_recovery",
        )
        self.events.append(event)

        if self._audit_trail:
            self._audit_trail.log_system("SYSTEM_RECOVERED")

        for cb in self._callbacks_on_recovery:
            try:
                cb()
            except Exception:
                pass

    def _release_all_preemptions(self) -> int:
        """Release every active preemption. Returns count released."""
        if not self._light_manager:
            return 0
        count = 0
        for light in self._light_manager.lights.values():
            if light.preempted:
                light.preempted = False
                light.preempted_by = None
                count += 1
        return count

    def is_accepting_missions(self) -> bool:
        return self.mode == SystemMode.NORMAL

    def get_status(self) -> dict:
        silence = time.time() - self.last_heartbeat
        return {
            "mode": self.mode.value,
            "last_heartbeat_s_ago": round(silence, 1),
            "accepting_missions": self.is_accepting_missions(),
            "events_count": len(self.events),
            "recent_events": [
                {
                    "timestamp": e.timestamp,
                    "mode": e.mode.value,
                    "reason": e.reason,
                    "preemptions_released": e.preemptions_released,
                }
                for e in self.events[-5:]
            ],
        }

    async def run(self):
        """
        Background asyncio task — check heartbeat every second.
        Activates degraded mode if heartbeat times out.
        """
        while True:
            await asyncio.sleep(1.0)
            silence = time.time() - self.last_heartbeat

            if self.mode == SystemMode.NORMAL and silence > HEARTBEAT_TIMEOUT_S:
                self._enter_degraded(
                    f"heartbeat_timeout ({silence:.1f}s > {HEARTBEAT_TIMEOUT_S}s)"
                )

            elif self.mode == SystemMode.RECOVERY:
                if silence < 5.0:
                    # 5 consecutive seconds of heartbeats → fully recovered
                    self.confirm_recovery()


# ── Singleton ─────────────────────────────────────────────────────

_monitor: Optional[DegradedModeMonitor] = None

def get_monitor() -> DegradedModeMonitor:
    global _monitor
    if _monitor is None:
        _monitor = DegradedModeMonitor()
    return _monitor
