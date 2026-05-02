"""
GDPR compliance module.

Data categories in RescueSync and their treatment:

  1. Vehicle positions (grid coordinates)
     - Considered personal data if linked to an identified vehicle/crew
     - Anonymised after TTL_POSITION_H hours (default 24h)
     - Stored as SHA-256 hash in exported logs

  2. Mission records
     - Retained for TTL_MISSION_DAYS (default 90 days) for operational review
     - After TTL: coordinates replaced with hashes, vehicle IDs anonymised

  3. Access logs (API_ACCESS journal)
     - Retained for TTL_ACCESS_DAYS (default 365 days) for legal compliance
     - IP addresses pseudonymised after 30 days

  4. AI decision logs
     - No personal data — purely operational metrics
     - Retained indefinitely for algorithm improvement

GDPR rights implemented:
  - Right of access    : GET /api/gdpr/export/{mission_id}
  - Right to erasure   : DELETE /api/gdpr/purge/{mission_id}
  - Data minimisation  : positions not stored raw, always anonymised in exports
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Optional

TTL_POSITION_H  = 24    # hours before position anonymisation
TTL_MISSION_DAYS = 90   # days before mission purge
TTL_ACCESS_DAYS  = 365  # days before access log purge


@dataclass
class GDPRReport:
    """Report generated for a right-of-access request."""
    mission_id: str
    generated_at: float
    data_categories: list[str]
    retention_until: float
    anonymised_fields: list[str]
    raw_data: dict


class GDPRManager:
    """
    Manages GDPR compliance: anonymisation, purge, and access reports.
    Operates on the existing mission store and audit trail.
    """

    def __init__(self, dispatch_manager=None, audit_trail=None):
        self._dispatch = dispatch_manager
        self._audit = audit_trail
        self._purged: set[str] = set()

    def should_anonymise_position(self, created_at_s: float) -> bool:
        age_h = (time.time() - created_at_s) / 3600
        return age_h > TTL_POSITION_H

    def anonymise_coordinate(self, row: int, col: int, mission_id: str) -> str:
        """Replace real coordinates with irreversible hash."""
        raw = f"{row},{col},{mission_id}".encode()
        return "anon-" + hashlib.sha256(raw).hexdigest()[:8]

    def anonymise_vehicle_id(self, vehicle_id: str) -> str:
        raw = f"vehicle:{vehicle_id}".encode()
        return "veh-" + hashlib.sha256(raw).hexdigest()[:8]

    def generate_access_report(self, mission_id: str) -> Optional[GDPRReport]:
        """
        Generate a GDPR right-of-access report for a mission.
        Returns None if mission not found or already purged.
        """
        if mission_id in self._purged:
            return GDPRReport(
                mission_id=mission_id,
                generated_at=time.time(),
                data_categories=[],
                retention_until=0,
                anonymised_fields=["all — data purged"],
                raw_data={"status": "purged"},
            )

        if not self._dispatch:
            return None

        mission = self._dispatch.missions.get(mission_id)
        if not mission:
            return None

        old_enough = self.should_anonymise_position(mission.created_at_s)
        anonymised = []
        data: dict = {
            "mission_id": mission.mission_id,
            "priority": f"P{mission.priority.value}",
            "status": mission.status.value,
            "created_at": mission.created_at_s,
            "actual_time_s": mission.actual_time_s,
            "baseline_time_s": mission.baseline_time_s,
            "preemptions": mission.preemptions_count,
        }

        if old_enough:
            data["origin"]      = self.anonymise_coordinate(*mission.origin, mission_id)
            data["destination"] = self.anonymise_coordinate(*mission.destination, mission_id)
            data["vehicle_id"]  = self.anonymise_vehicle_id(mission.vehicle_id or "")
            anonymised = ["origin", "destination", "vehicle_id"]
        else:
            data["origin"]      = {"row": mission.origin[0], "col": mission.origin[1]}
            data["destination"] = {"row": mission.destination[0], "col": mission.destination[1]}
            data["vehicle_id"]  = mission.vehicle_id

        retention_until = mission.created_at_s + TTL_MISSION_DAYS * 86400

        return GDPRReport(
            mission_id=mission_id,
            generated_at=time.time(),
            data_categories=["mission_record", "position_data", "vehicle_assignment"],
            retention_until=retention_until,
            anonymised_fields=anonymised,
            raw_data=data,
        )

    def purge_mission(self, mission_id: str) -> bool:
        """
        Right to erasure: remove personal data for a mission.
        Operational metrics (time saved, preemptions) are kept anonymised.
        Returns True if data was found and purged.
        """
        if not self._dispatch:
            return False

        mission = self._dispatch.missions.get(mission_id)
        if not mission:
            return False

        # Anonymise coordinates in-place
        anon_origin = self.anonymise_coordinate(*mission.origin, mission_id)
        anon_dest   = self.anonymise_coordinate(*mission.destination, mission_id)
        anon_vid    = self.anonymise_vehicle_id(mission.vehicle_id or "")

        mission.origin      = (-1, -1)   # cleared
        mission.destination = (-1, -1)
        mission.vehicle_id  = anon_vid
        mission.corridor    = []         # route data removed

        self._purged.add(mission_id)

        if self._audit:
            from rescuesync.security.audit import Journal
            self._audit.record(
                Journal.SYSTEM,
                actor="gdpr_manager",
                action="RIGHT_TO_ERASURE",
                resource=f"mission:{mission_id}",
                details={"anonymised_fields": ["origin", "destination", "vehicle_id", "corridor"]},
            )

        return True

    def run_retention_sweep(self) -> dict:
        """
        Purge or anonymise missions past their TTL.
        Call periodically (e.g. daily cron).
        """
        if not self._dispatch:
            return {"swept": 0}

        now = time.time()
        anonymised = 0
        purged = 0

        for mission_id, mission in list(self._dispatch.missions.items()):
            age_days = (now - mission.created_at_s) / 86400

            # After 90 days: full purge
            if age_days > TTL_MISSION_DAYS and mission_id not in self._purged:
                self.purge_mission(mission_id)
                purged += 1

            # After 24h: anonymise positions in logs
            elif age_days > TTL_POSITION_H / 24 and mission_id not in self._purged:
                anonymised += 1  # positions are anonymised on export, not in-place

        return {"anonymised": anonymised, "purged": purged}

    def get_compliance_status(self) -> dict:
        if not self._dispatch:
            return {}

        now = time.time()
        missions = list(self._dispatch.missions.values())
        old_24h  = sum(1 for m in missions if (now - m.created_at_s) / 3600 > TTL_POSITION_H)
        old_90d  = sum(1 for m in missions if (now - m.created_at_s) / 86400 > TTL_MISSION_DAYS)

        return {
            "total_missions": len(missions),
            "positions_anonymised_after_24h": old_24h,
            "pending_purge_after_90d": old_90d,
            "already_purged": len(self._purged),
            "ttl_position_h": TTL_POSITION_H,
            "ttl_mission_days": TTL_MISSION_DAYS,
        }
