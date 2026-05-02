"""
Immutable hash-chained audit trail.

Why hash chaining:
  Each log entry contains SHA-256(previous_entry_json).
  To tamper with entry N, you'd need to recompute entries N+1…end.
  Verifying the chain integrity is O(N) and takes < 1 second for 10k entries.

Three separate journals:
  - AI_DECISION : corridor planning, preemptions, conflicts (from core/logger.py)
  - API_ACCESS  : every authenticated API call
  - SYSTEM      : startup, shutdown, degraded mode, errors

In production: append to a write-once PostgreSQL table or S3 bucket.
For demo: in-memory + JSON export.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class Journal(Enum):
    AI_DECISION = "ai_decision"   # corridor, dispatch, preemption
    API_ACCESS  = "api_access"    # every HTTP/WS request
    SYSTEM      = "system"        # startup, shutdown, degraded mode


@dataclass
class AuditEntry:
    """One immutable audit log entry."""
    entry_id:    int
    journal:     str
    timestamp:   float
    actor:       str            # user_id, "system", "simulation"
    action:      str            # human-readable verb
    resource:    str            # what was acted on
    details:     dict           # structured data
    prev_hash:   str            # SHA-256 of previous entry in journal
    entry_hash:  str = ""       # SHA-256 of this entry (set on creation)

    def compute_hash(self) -> str:
        """Deterministic hash of all fields except entry_hash itself."""
        payload = json.dumps({
            "entry_id":  self.entry_id,
            "journal":   self.journal,
            "timestamp": self.timestamp,
            "actor":     self.actor,
            "action":    self.action,
            "resource":  self.resource,
            "details":   self.details,
            "prev_hash": self.prev_hash,
        }, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    def to_dict(self) -> dict:
        return asdict(self)


class AuditTrail:
    """
    Append-only, hash-chained audit log.
    Thread-safe for single-process use (asyncio).
    """

    GENESIS_HASH = "0" * 64   # sentinel for first entry in each journal

    def __init__(self):
        self._journals: dict[Journal, list[AuditEntry]] = {j: [] for j in Journal}
        self._counters: dict[Journal, int] = {j: 0 for j in Journal}
        self._last_hash: dict[Journal, str] = {j: self.GENESIS_HASH for j in Journal}

    def record(
        self,
        journal: Journal,
        actor: str,
        action: str,
        resource: str,
        details: dict[str, Any] | None = None,
    ) -> AuditEntry:
        """Append an immutable entry to the journal. Returns the created entry."""
        j = journal
        self._counters[j] += 1

        entry = AuditEntry(
            entry_id=self._counters[j],
            journal=j.value,
            timestamp=time.time(),
            actor=actor,
            action=action,
            resource=resource,
            details=details or {},
            prev_hash=self._last_hash[j],
        )
        entry.entry_hash = entry.compute_hash()
        self._last_hash[j] = entry.entry_hash
        self._journals[j].append(entry)
        return entry

    # ── Convenience wrappers ───────────────────────────────────────

    def log_api_access(self, user_id: str, method: str, path: str,
                       status_code: int, ip: str = ""):
        self.record(
            Journal.API_ACCESS,
            actor=user_id,
            action=f"{method} {path}",
            resource=path,
            details={"status_code": status_code, "ip": ip},
        )

    def log_ai_decision(self, actor: str, action: str, mission_id: str,
                        metrics: dict | None = None):
        self.record(
            Journal.AI_DECISION,
            actor=actor,
            action=action,
            resource=f"mission:{mission_id}",
            details=metrics or {},
        )

    def log_system(self, action: str, details: dict | None = None):
        self.record(
            Journal.SYSTEM,
            actor="system",
            action=action,
            resource="system",
            details=details or {},
        )

    # ── Verification ──────────────────────────────────────────────

    def verify_chain(self, journal: Journal) -> tuple[bool, Optional[int]]:
        """
        Verify the hash chain integrity for a journal.
        Returns (is_valid, first_broken_entry_id).
        """
        entries = self._journals[journal]
        prev_hash = self.GENESIS_HASH

        for entry in entries:
            expected = entry.compute_hash()
            if entry.entry_hash != expected:
                return False, entry.entry_id
            if entry.prev_hash != prev_hash:
                return False, entry.entry_id
            prev_hash = entry.entry_hash

        return True, None

    def verify_all(self) -> dict[str, bool]:
        """Verify all journals. Returns dict journal_name -> is_valid."""
        results = {}
        for journal in Journal:
            valid, broken_at = self.verify_chain(journal)
            results[journal.value] = valid
            if not valid:
                results[f"{journal.value}_broken_at"] = broken_at
        return results

    # ── Queries ───────────────────────────────────────────────────

    def get_entries(self, journal: Journal, limit: int = 100) -> list[AuditEntry]:
        return list(reversed(self._journals[journal]))[:limit]

    def get_by_actor(self, actor: str) -> list[AuditEntry]:
        all_entries = []
        for entries in self._journals.values():
            all_entries.extend(e for e in entries if e.actor == actor)
        return sorted(all_entries, key=lambda e: e.timestamp, reverse=True)

    # ── Export ────────────────────────────────────────────────────

    def export_journal(self, journal: Journal) -> str:
        """Export a full journal as a signed JSON string."""
        entries = self._journals[journal]
        valid, _ = self.verify_chain(journal)
        return json.dumps({
            "journal": journal.value,
            "exported_at": time.time(),
            "chain_valid": valid,
            "entry_count": len(entries),
            "head_hash": self._last_hash[journal],
            "entries": [e.to_dict() for e in entries],
        }, indent=2, default=str)

    def summary(self) -> dict:
        return {
            j.value: {
                "count": len(self._journals[j]),
                "head_hash": self._last_hash[j][:12] + "…",
            }
            for j in Journal
        }


# ── Singleton ─────────────────────────────────────────────────────

_audit_trail: AuditTrail | None = None

def get_audit_trail() -> AuditTrail:
    global _audit_trail
    if _audit_trail is None:
        _audit_trail = AuditTrail()
        _audit_trail.log_system("SYSTEM_START", {"version": "0.1.0"})
    return _audit_trail
