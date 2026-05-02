"""
Structured decision logger — immutable audit trail for every AI decision.

Design choices:
- Every decision is logged with: timestamp, type, details, metrics
- Decision types: DISPATCH, PREEMPTION, REPLAN, CONFLICT, CORRIDOR, RELEASE
- Stored in-memory for simulation, designed to be persisted to PostgreSQL later
- Each log entry is immutable once created
- Supports export to JSON for analysis and compliance
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class DecisionType(Enum):
    DISPATCH = "DISPATCH"           # Vehicle assigned to mission
    CORRIDOR_CREATED = "CORRIDOR_CREATED"  # Green corridor computed
    CORRIDOR_REPLAN = "CORRIDOR_REPLAN"    # Corridor replanned
    PREEMPTION = "PREEMPTION"       # Traffic light preempted
    PREEMPTION_RELEASE = "PREEMPTION_RELEASE"  # Preemption released
    CONFLICT = "CONFLICT"           # Two corridors conflicted
    CONFLICT_RESOLVED = "CONFLICT_RESOLVED"
    MISSION_COMPLETE = "MISSION_COMPLETE"
    VEHICLE_ARRIVED = "VEHICLE_ARRIVED"
    DELAY_DETECTED = "DELAY_DETECTED"
    FALLBACK = "FALLBACK"           # Degraded mode activated


@dataclass(frozen=True)
class DecisionLog:
    """An immutable log entry for an AI decision."""
    timestamp_s: float          # simulation time
    decision_type: str          # DecisionType value
    mission_id: str | None = None
    vehicle_id: str | None = None
    node_id: tuple[int, int] | None = None
    details: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


class DecisionLogger:
    """Collects and stores all decision logs."""

    def __init__(self):
        self._logs: list[DecisionLog] = []

    def log(
        self,
        sim_time: float,
        decision_type: DecisionType,
        mission_id: str | None = None,
        vehicle_id: str | None = None,
        node_id: tuple[int, int] | None = None,
        details: str = "",
        metrics: dict[str, Any] | None = None,
    ):
        entry = DecisionLog(
            timestamp_s=sim_time,
            decision_type=decision_type.value,
            mission_id=mission_id,
            vehicle_id=vehicle_id,
            node_id=node_id,
            details=details,
            metrics=metrics or {},
        )
        self._logs.append(entry)

    @property
    def entries(self) -> list[DecisionLog]:
        return list(self._logs)

    def get_by_mission(self, mission_id: str) -> list[DecisionLog]:
        return [e for e in self._logs if e.mission_id == mission_id]

    def get_by_type(self, decision_type: DecisionType) -> list[DecisionLog]:
        return [e for e in self._logs if e.decision_type == decision_type.value]

    def summary(self) -> dict:
        """Summary statistics of all logged decisions."""
        counts: dict[str, int] = {}
        for entry in self._logs:
            counts[entry.decision_type] = counts.get(entry.decision_type, 0) + 1
        return {
            "total_decisions": len(self._logs),
            "by_type": counts,
        }

    def export_json(self) -> str:
        return json.dumps(
            [e.to_dict() for e in self._logs],
            indent=2,
            default=str,
        )
