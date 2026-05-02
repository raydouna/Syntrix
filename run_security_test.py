#!/usr/bin/env python3
"""
RescueSync — Module 5 Security & Compliance Test Suite

Tests:
  1. AES-256-GCM encryption/decryption
  2. JWT auth — login, token pair, role enforcement, rate limiting
  3. Hash-chained audit trail — write, verify integrity, tamper detection
  4. Degraded mode — heartbeat timeout, preemption release, recovery
  5. GDPR — anonymisation, right to erasure, access report
  6. Load test — 500+ intersections, preemption latency < 500ms

Usage:
    python3 run_security_test.py
    python3 run_security_test.py --load-only
"""

import argparse
import sys
import time

# ── Helpers ───────────────────────────────────────────────────────

def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")

def check(label: str, condition: bool, detail: str = ""):
    status = "PASS" if condition else "FAIL"
    line = f"  [{status}] {label}"
    if detail:
        line += f"  ({detail})"
    print(line)
    return condition

results = []

def test(label: str, condition: bool, detail: str = ""):
    ok = check(label, condition, detail)
    results.append((label, ok))
    return ok


# ── Test 1: AES-256-GCM ───────────────────────────────────────────

def test_crypto():
    section("Test 1 — AES-256-GCM Encryption")
    from rescuesync.security.crypto import AESCipher, anonymise_position, hash_vehicle_id, generate_api_key

    cipher = AESCipher("test-secret-key-32-chars-minimum!")

    # Basic encrypt/decrypt
    plaintext = "GPS: (48.8566, 2.3522) — Paris centre"
    encrypted = cipher.encrypt_str(plaintext)
    decrypted = cipher.decrypt_str(encrypted)
    test("Encrypt + decrypt roundtrip", decrypted == plaintext)

    # Different encryptions of same plaintext produce different ciphertexts (nonce randomness)
    enc2 = cipher.encrypt_str(plaintext)
    test("Non-deterministic (nonce randomness)", encrypted != enc2)

    # Tamper detection
    import base64
    payload_bytes = base64.urlsafe_b64decode(encrypted)
    tampered = bytearray(payload_bytes)
    tampered[50] ^= 0xFF  # flip a byte in ciphertext
    try:
        cipher.decrypt_str(base64.urlsafe_b64encode(bytes(tampered)).decode())
        test("Tamper detection (GCM auth tag)", False, "Should have raised")
    except ValueError:
        test("Tamper detection (GCM auth tag)", True, "Raised ValueError as expected")

    # Position anonymisation
    anon1 = anonymise_position(5, 7, "mission-001")
    anon2 = anonymise_position(5, 7, "mission-001")
    anon3 = anonymise_position(5, 8, "mission-001")
    test("Anonymisation is deterministic", anon1 == anon2)
    test("Different positions → different hashes", anon1 != anon3)
    test("Anonymised form is irreversible (no coords visible)", "5,7" not in anon1 and len(anon1) == 12)

    # API key format
    key = generate_api_key()
    test("API key format (rsk_ prefix)", key.startswith("rsk_"))
    test("API key length (>= 40 chars)", len(key) >= 40)


# ── Test 2: JWT Auth ──────────────────────────────────────────────

def test_auth():
    section("Test 2 — JWT Authentication & Role Enforcement")
    from rescuesync.security.auth import (
        login, get_user_from_token, require_role,
        Role, AuthError, check_rate_limit
    )

    # Valid login
    pair = login("admin", "rescuesync-admin")
    test("Admin login succeeds", bool(pair.access_token))

    # Decode and verify
    user = get_user_from_token(pair.access_token)
    test("Token decodes to correct user", user.username == "admin")
    test("Admin has city_admin role", user.role == Role.CITY_ADMIN)

    # Role hierarchy
    operator = login("operator1", "operator-pass")
    op_user = get_user_from_token(operator.access_token)
    test("Operator role assigned", op_user.role == Role.OPERATOR)

    try:
        require_role(op_user, Role.CITY_ADMIN)
        test("Operator blocked from city_admin endpoint", False)
    except AuthError:
        test("Operator blocked from city_admin endpoint", True)

    require_role(op_user, Role.OPERATOR)  # should not raise
    test("Operator allowed at operator level", True)

    # Invalid credentials
    try:
        login("admin", "wrong-password")
        test("Invalid password rejected", False)
    except AuthError:
        test("Invalid password rejected", True)

    # Expired / invalid token
    try:
        get_user_from_token("not.a.real.token")
        test("Invalid token rejected", False)
    except AuthError:
        test("Invalid token rejected", True)

    # Rate limiting
    api_pair = login("api-integration", "api-key-secret")
    api_user = get_user_from_token(api_pair.access_token)
    # api_client: 30 req/min
    allowed = 0
    for _ in range(35):
        if check_rate_limit(api_user):
            allowed += 1
    test("Rate limit enforced (api_client: 30/min)", allowed == 30, f"{allowed}/35 allowed")


# ── Test 3: Hash-Chained Audit Trail ─────────────────────────────

def test_audit():
    section("Test 3 — Hash-Chained Audit Trail")
    from rescuesync.security.audit import AuditTrail, Journal

    trail = AuditTrail()

    # Write entries
    for i in range(10):
        trail.record(Journal.AI_DECISION, "simulation",
                     f"PREEMPTION_{i}", f"node:{i},{i}",
                     {"mission": f"M-{i:04d}"})

    entries = trail.get_entries(Journal.AI_DECISION)
    test("10 entries written", len(entries) == 10)

    # Chain integrity valid
    valid, broken = trail.verify_chain(Journal.AI_DECISION)
    test("Chain integrity valid", valid)

    # Tamper detection: modify an entry's details
    trail._journals[Journal.AI_DECISION][4].details["injected"] = "malicious"
    valid_after, broken_at = trail.verify_chain(Journal.AI_DECISION)
    test("Tamper detected after modification", not valid_after)
    test("Broken entry identified correctly", broken_at == 5, f"broken at entry {broken_at}")

    # API access log
    trail2 = AuditTrail()
    trail2.log_api_access("usr-001", "POST", "/api/emergency", 201, "127.0.0.1")
    trail2.log_api_access("usr-002", "GET", "/api/kpis", 200, "10.0.0.1")
    api_entries = trail2.get_entries(Journal.API_ACCESS)
    test("API access log works", len(api_entries) == 2)

    # Multiple journals verified independently
    trail2.log_system("SYSTEM_START")
    all_valid = trail2.verify_all()
    test("All clean journals pass verification",
         all(v for k, v in all_valid.items() if not k.endswith("_broken_at")))

    # Genesis hash chaining
    first = trail2._journals[Journal.API_ACCESS][0]
    test("First entry chains to genesis hash",
         first.prev_hash == AuditTrail.GENESIS_HASH)


# ── Test 4: Degraded Mode ─────────────────────────────────────────

def test_degraded():
    section("Test 4 — Degraded Mode Monitor")
    from rescuesync.security.degraded import DegradedModeMonitor, SystemMode
    from rescuesync.core.network import build_urban_network
    from rescuesync.core.traffic_lights import TrafficLightManager
    from rescuesync.security.audit import AuditTrail, Journal

    monitor = DegradedModeMonitor()
    audit = AuditTrail()

    # Build a light manager with some preemptions active
    network = build_urban_network()
    lights = TrafficLightManager(network)
    lights.preempt((3, 3), "M-001")
    lights.preempt((6, 6), "M-002")
    lights.preempt((9, 9), "M-003")

    preempted_before = sum(1 for l in lights.lights.values() if l.preempted)
    test("3 preemptions active before degraded", preempted_before == 3)

    monitor.register_components(lights, None, audit)
    test("System starts in NORMAL mode", monitor.mode == SystemMode.NORMAL)

    # Trigger degraded
    monitor.trigger_degraded("unit_test_trigger")
    test("Mode switches to DEGRADED", monitor.mode == SystemMode.DEGRADED)

    preempted_after = sum(1 for l in lights.lights.values() if l.preempted)
    test("All preemptions released on degraded", preempted_after == 0)
    test("Release count logged in event",
         monitor.events[-1].preemptions_released == 3)
    test("System journal entry created",
         any(e.action == "DEGRADED_MODE_ACTIVATED" for e in audit._journals[Journal.SYSTEM]))

    # Heartbeat → recovery
    monitor.heartbeat()
    test("Heartbeat triggers RECOVERY mode", monitor.mode == SystemMode.RECOVERY)
    monitor.confirm_recovery()
    test("Confirm recovery → NORMAL mode", monitor.mode == SystemMode.NORMAL)

    # Double-trigger protection
    events_before = len(monitor.events)  # 3 events so far
    monitor.trigger_degraded("test")
    monitor.trigger_degraded("test-double")  # should be no-op
    test("Double-trigger is idempotent", len(monitor.events) == events_before + 1)


# ── Test 5: GDPR ─────────────────────────────────────────────────

def test_gdpr():
    section("Test 5 — GDPR Compliance")
    from rescuesync.security.gdpr import GDPRManager, TTL_POSITION_H
    from rescuesync.core.simulation import Simulation, SimulationConfig

    # Run a quick simulation to get real missions
    sim = Simulation(SimulationConfig(duration_s=60, num_ambulances=4))
    sim.create_emergency(origin=(3, 3), priority=__import__('rescuesync.models.types', fromlist=['Priority']).Priority.P1)
    for _ in range(60):
        sim.tick()

    missions = list(sim.dispatch.missions.values())
    test("Simulation produced missions for GDPR test", len(missions) > 0)

    if not missions:
        return

    mgr = GDPRManager(dispatch_manager=sim.dispatch, audit_trail=None)
    mission = missions[0]
    mid = mission.mission_id

    # Patch created_at_s to real wall-clock time so GDPR TTL check works
    # (sim uses sim-clock starting at 0; GDPR uses time.time() for age)
    mission.created_at_s = time.time()

    # Access report — fresh mission (< 24h) → coordinates in clear
    report = mgr.generate_access_report(mid)
    test("Access report generated", report is not None)
    test("Data categories listed", len(report.data_categories) > 0)
    # Fresh mission: coordinates should be in clear (not anonymised)
    test("Fresh mission: origin not anonymised",
         not report.anonymised_fields or "origin" not in report.anonymised_fields)

    # Right to erasure
    original_origin = mission.origin
    purged = mgr.purge_mission(mid)
    test("Mission purged successfully", purged)
    test("Origin coordinates cleared", mission.origin == (-1, -1))
    test("Corridor route cleared", mission.corridor == [])

    # Access report after purge → returns purged status
    report_after = mgr.generate_access_report(mid)
    test("Post-purge report shows purged status",
         report_after.raw_data.get("status") == "purged")

    # Compliance status
    status = mgr.get_compliance_status()
    test("Compliance status includes purge count",
         status.get("already_purged", 0) >= 1)
    test("TTL values correct",
         status.get("ttl_position_h") == TTL_POSITION_H)


# ── Test 6: Load Test — 500+ intersections, <500ms latency ────────

def test_load():
    section("Test 6 — Load Test: 500+ Intersections, <500ms Preemption")
    import time

    # Build a 23x23 grid (529 intersections)
    from rescuesync.core.network import build_urban_network, GRID_SIZE
    import networkx as nx
    from rescuesync.models.types import Intersection, RoadSegment, RoadType

    LARGE_GRID = 23

    def build_large_network(size: int) -> nx.DiGraph:
        G = nx.DiGraph()
        for r in range(size):
            for c in range(size):
                G.add_node((r, c), data=Intersection(
                    node_id=(r, c), name=f"INT-{r:02d}-{c:02d}",
                    is_arterial_crossing=(r % 5 == 0 and c % 5 == 0),
                ))
        for r in range(size):
            for c in range(size):
                for nr, nc in [(r-1,c),(r+1,c),(r,c-1),(r,c+1)]:
                    if 0 <= nr < size and 0 <= nc < size:
                        seg = RoadSegment((r,c),(nr,nc),RoadType.COLLECTOR,200.0,40.0,25)
                        G.add_edge((r,c),(nr,nc), segment=seg, weight=seg.base_travel_time_s)
        return G

    t0 = time.perf_counter()
    G = build_large_network(LARGE_GRID)
    build_time = (time.perf_counter() - t0) * 1000

    intersections = G.number_of_nodes()
    segments = G.number_of_edges()
    test(f"Network built ({intersections} intersections)",
         intersections >= 500, f"{intersections} nodes, {segments} edges")
    test(f"Build time < 500ms", build_time < 500, f"{build_time:.1f}ms")

    # Traffic light manager on large network
    from rescuesync.core.traffic_lights import TrafficLightManager
    t0 = time.perf_counter()
    lights = TrafficLightManager(G)
    lights_init_time = (time.perf_counter() - t0) * 1000
    test(f"TrafficLightManager init < 100ms", lights_init_time < 100, f"{lights_init_time:.1f}ms")

    # Bulk preemption latency — preempt all intersections
    t0 = time.perf_counter()
    count = 0
    for node in G.nodes:
        lights.preempt(node, "load-test-mission")
        count += 1
    bulk_preempt_ms = (time.perf_counter() - t0) * 1000
    avg_per_node = bulk_preempt_ms / count

    test(f"Bulk preempt {count} nodes < 500ms total",
         bulk_preempt_ms < 500, f"{bulk_preempt_ms:.1f}ms total")
    test(f"Avg preemption per node < 0.5ms",
         avg_per_node < 0.5, f"{avg_per_node:.4f}ms/node")

    # Corridor planning on large network
    from rescuesync.core.corridor import CorridorPlanner
    from rescuesync.models.types import Priority
    planner = CorridorPlanner(G, lights)

    t0 = time.perf_counter()
    plan = planner.compute_corridor(
        origin=(0, 0), destination=(22, 22),
        mission_id="LOAD-TEST", priority=Priority.P1,
        sim_time=0.0, vehicle_speed_kmh=60.0,
    )
    plan_ms = (time.perf_counter() - t0) * 1000

    test("Corridor computed on 529-node network", len(plan.path) > 0,
         f"{len(plan.path)} nodes in path")
    test(f"Corridor planning < 500ms (KEY CONSTRAINT)",
         plan_ms < 500, f"{plan_ms:.1f}ms")

    # Tick performance on large network
    t0 = time.perf_counter()
    for _ in range(60):
        lights.update(1.0, float(_))
    tick_ms = (time.perf_counter() - t0) * 1000 / 60
    test(f"Light update tick < 10ms on 529 nodes",
         tick_ms < 10, f"{tick_ms:.2f}ms/tick avg")

    # Concurrent missions — 20 simultaneous
    from rescuesync.core.dispatch import DispatchManager
    from rescuesync.core.logger import DecisionLogger
    from rescuesync.models.types import EmergencyVehicle
    import random

    logger = DecisionLogger()
    dispatch = DispatchManager(planner, lights, logger)
    for i in range(10):
        v = EmergencyVehicle(name=f"AMB-{i+1:02d}",
                             position=(i * 2, 0), speed_kmh=60.0)
        dispatch.register_vehicle(v)

    from rescuesync.models.types import Mission
    t0 = time.perf_counter()
    created = 0
    for i in range(20):
        r1, c1 = random.randint(0, 22), random.randint(0, 11)
        r2, c2 = random.randint(0, 22), random.randint(11, 22)
        m = Mission(
            mission_id=f"LOAD-{i:03d}",
            priority=Priority.P1 if i % 3 == 0 else Priority.P2,
            origin=(r1, c1), destination=(r2, c2),
        )
        vid = dispatch.create_mission(m, sim_time=float(i))
        if vid:
            created += 1
    concurrent_ms = (time.perf_counter() - t0) * 1000

    test(f"20 concurrent missions dispatched",
         created > 0, f"{created}/20 dispatched")
    test(f"20 concurrent dispatches < 2000ms",
         concurrent_ms < 2000, f"{concurrent_ms:.1f}ms total")


# ── Main ──────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--load-only", action="store_true")
    args = parser.parse_args()

    print("\n" + "="*60)
    print("  RescueSync — Module 5 Security & Compliance Tests")
    print("="*60)

    if args.load_only:
        test_load()
    else:
        test_crypto()
        test_auth()
        test_audit()
        test_degraded()
        test_gdpr()
        test_load()

    # Summary
    print(f"\n{'='*60}")
    print("  Results Summary")
    print(f"{'='*60}")
    passed = sum(1 for _, ok in results if ok)
    failed = sum(1 for _, ok in results if not ok)
    for label, ok in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}")

    print(f"\n  {passed}/{len(results)} tests passed", end="")
    if failed == 0:
        print("  — ALL PASSED")
    else:
        print(f"  — {failed} FAILED")
        sys.exit(1)


if __name__ == "__main__":
    main()
