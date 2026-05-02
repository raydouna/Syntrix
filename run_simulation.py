#!/usr/bin/env python3
"""
RescueSync — Simulation Runner & Stress Test

Usage:
    python run_simulation.py              # Standard demo (1 hour, 8 ambulances)
    python run_simulation.py --stress     # Stress test (20+ simultaneous missions)
    python run_simulation.py --quick      # Quick demo (5 minutes)
"""

import argparse
import json
import sys
import time

from rescuesync.core.simulation import Simulation, SimulationConfig
from rescuesync.models.types import Priority


def print_header(text: str):
    print(f"\n{'='*60}")
    print(f"  {text}")
    print(f"{'='*60}")


def run_demo(duration_s: float = 3600.0):
    """Run a standard 1-hour simulation with random emergencies."""
    print_header("RescueSync — Standard Simulation Demo")
    print(f"  Duration: {duration_s/60:.0f} minutes | 12x12 grid | 8 ambulances")
    print(f"  Tick interval: 1s | Random emergencies every 30-180s")
    print()

    config = SimulationConfig(
        duration_s=duration_s,
        num_ambulances=8,
        start_hour=8,  # morning rush
    )
    sim = Simulation(config)

    start = time.time()
    state = sim.run()
    elapsed = time.time() - start

    report = sim.get_full_report()
    print_report(report, elapsed)
    return report


def run_stress_test():
    """Stress test: 20+ simultaneous missions, heavy traffic."""
    print_header("RescueSync — STRESS TEST")
    print(f"  20+ simultaneous missions | Peak hour traffic")
    print()

    config = SimulationConfig(
        duration_s=600.0,  # 10 minutes
        num_ambulances=8,
        start_hour=8,
        tick_interval_s=1.0,
    )
    sim = Simulation(config)

    # Create a burst of 20 emergencies in the first 30 seconds
    schedule = []
    for i in range(20):
        t = 5.0 + i * 1.5  # one every 1.5 seconds
        priority = Priority.P1 if i % 3 == 0 else Priority.P2
        schedule.append((t, {"priority": priority}))

    # Then steady state for the rest
    t = 60.0
    while t < 540.0:
        priority = Priority.P1 if t % 90 < 30 else Priority.P2
        schedule.append((t, {"priority": priority}))
        t += 20.0

    start = time.time()
    state = sim.run(mission_schedule=schedule)
    elapsed = time.time() - start

    report = sim.get_full_report()
    print_report(report, elapsed)

    # Stress test validation
    print_header("Stress Test Validation")
    kpis = report["kpis"]
    missions_completed = kpis["missions_completed"]
    avg_saved = kpis["avg_time_saved_pct"]

    checks = [
        ("Missions completed > 0", missions_completed > 0),
        ("Average time saved > 0%", avg_saved > 0),
        ("No system crash", True),
        ("144 intersections managed", report["network"]["intersections"] == 144),
    ]

    all_passed = True
    for name, passed in checks:
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {name}")
        if not passed:
            all_passed = False

    print()
    if all_passed:
        print("  ALL CHECKS PASSED")
    else:
        print("  SOME CHECKS FAILED")

    return report


def print_report(report: dict, elapsed: float):
    """Pretty-print simulation results."""
    sim = report["simulation"]
    net = report["network"]
    kpis = report["kpis"]
    traffic = report["ambient_traffic"]
    decisions = report["decisions"]

    print_header("Simulation Results")

    print(f"\n  Network:")
    print(f"    Intersections:     {net['intersections']}")
    print(f"    Road segments:     {net['road_segments']}")
    print(f"    Arterial:          {net['arterial_segments']}")
    print(f"    Collector:         {net['collector_segments']}")
    print(f"    Local:             {net['local_segments']}")

    print(f"\n  Performance KPIs:")
    print(f"    Missions completed:     {kpis['missions_completed']}")
    print(f"    Missions still active:  {kpis.get('missions_active', 0)}")
    print(f"    Avg response time:      {kpis.get('avg_response_time_s', 0):.1f}s")
    print(f"    Avg time saved:         {kpis['avg_time_saved_pct']:.1f}%")
    print(f"    Total preemptions:      {kpis['total_preemptions']}")
    print(f"    Red lights avoided:     {kpis['total_red_lights_avoided']}")

    print(f"\n  Ambient Traffic:")
    print(f"    Civilian vehicles:      {traffic['total_civilians']}")
    print(f"    Waiting at red:         {traffic['waiting_at_red']}")

    print(f"\n  AI Decisions:")
    print(f"    Total logged:           {decisions['total_decisions']}")
    for dtype, count in sorted(decisions.get("by_type", {}).items()):
        print(f"      {dtype}: {count}")

    print(f"\n  Execution:")
    print(f"    Simulated time:         {sim['duration_s']/60:.0f} min")
    print(f"    Wall clock time:        {elapsed:.2f}s")
    print(f"    Speed factor:           {sim['duration_s']/elapsed:.0f}x real-time")
    print()


def main():
    parser = argparse.ArgumentParser(description="RescueSync Simulation Runner")
    parser.add_argument("--stress", action="store_true", help="Run stress test")
    parser.add_argument("--quick", action="store_true", help="Quick 5-min demo")
    parser.add_argument("--json", action="store_true", help="Output report as JSON")
    args = parser.parse_args()

    if args.stress:
        report = run_stress_test()
    elif args.quick:
        report = run_demo(duration_s=300.0)
    else:
        report = run_demo()

    if args.json:
        print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
