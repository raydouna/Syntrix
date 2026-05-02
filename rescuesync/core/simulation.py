"""
Simulation orchestrator — runs the complete RescueSync simulation.

Ties together: network, traffic lights, ambient traffic, corridor planner,
dispatch manager, and decision logger into a single tick-based simulation loop.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from rescuesync.models.types import (
    EmergencyVehicle,
    Mission,
    Priority,
)
from rescuesync.core.network import build_urban_network, get_network_stats, GRID_SIZE
from rescuesync.core.traffic_lights import TrafficLightManager, get_time_period
from rescuesync.core.traffic_sim import AmbientTrafficSimulator
from rescuesync.core.corridor import CorridorPlanner
from rescuesync.core.dispatch import DispatchManager
from rescuesync.core.logger import DecisionLogger


@dataclass
class SimulationConfig:
    """Configuration for a simulation run."""
    tick_interval_s: float = 1.0       # simulation step size
    duration_s: float = 3600.0         # total simulation time (1 hour default)
    start_hour: int = 8                # starting hour of day (for traffic patterns)
    num_ambulances: int = 8            # number of emergency vehicles
    random_seed: int | None = 42       # for reproducibility


@dataclass
class SimulationState:
    """Current state of the simulation — snapshot for external consumers."""
    sim_time: float = 0.0
    tick: int = 0
    missions_created: int = 0
    missions_completed: int = 0
    missions_active: int = 0
    civilian_vehicles: int = 0
    preemptions_total: int = 0
    avg_time_saved_pct: float = 0.0


class Simulation:
    """Main simulation engine."""

    def __init__(self, config: SimulationConfig | None = None):
        self.config = config or SimulationConfig()
        if self.config.random_seed is not None:
            random.seed(self.config.random_seed)

        # Build all components
        self.network = build_urban_network()
        self.logger = DecisionLogger()
        self.light_manager = TrafficLightManager(self.network)
        self.traffic_sim = AmbientTrafficSimulator(self.network, self.light_manager)
        self.corridor_planner = CorridorPlanner(self.network, self.light_manager)
        self.dispatch = DispatchManager(
            self.corridor_planner, self.light_manager, self.logger
        )

        # State
        self.sim_time = 0.0
        self.tick_count = 0
        self._mission_counter = 0

        # Initialize ambulances
        self._init_vehicles()

    def _init_vehicles(self):
        """Place ambulances at strategic positions (hospitals/stations)."""
        # Place vehicles at arterial crossings spread across the grid
        positions = [
            (0, 0), (0, 6), (0, 11),
            (6, 0), (6, 6), (6, 11),
            (11, 0), (11, 6),
        ]
        for i in range(min(self.config.num_ambulances, len(positions))):
            vehicle = EmergencyVehicle(
                name=f"AMB-{i+1:02d}",
                position=positions[i],
                speed_kmh=60.0,
            )
            self.dispatch.register_vehicle(vehicle)

    def tick(self):
        """Advance simulation by one tick."""
        dt = self.config.tick_interval_s
        hour = (self.config.start_hour + int(self.sim_time / 3600)) % 24
        period = get_time_period(hour)

        # 1. Update traffic lights
        self.light_manager.update(dt, self.sim_time)

        # 2. Update ambient traffic
        corridor_edges = self.dispatch.get_all_corridor_edges()
        self.traffic_sim.set_active_corridors(corridor_edges)
        self.traffic_sim.update(dt, self.sim_time, period)

        # 3. Update active corridors (move vehicles, execute preemptions)
        self.dispatch.update(dt, self.sim_time)

        # 4. Advance time
        self.sim_time += dt
        self.tick_count += 1

    def create_emergency(
        self,
        origin: tuple[int, int] | None = None,
        destination: tuple[int, int] | None = None,
        priority: Priority = Priority.P2,
    ) -> str | None:
        """
        Create a new emergency mission.
        If origin/destination not specified, generates random valid locations.
        Returns the mission_id or None if dispatch failed.
        """
        if origin is None:
            origin = (random.randint(0, GRID_SIZE - 1), random.randint(0, GRID_SIZE - 1))
        if destination is None:
            # Destination = nearest "hospital" (grid corners / arterial crossings)
            hospitals = [(0, 0), (0, 11), (11, 0), (11, 11), (6, 6)]
            destination = min(
                hospitals,
                key=lambda h: abs(h[0] - origin[0]) + abs(h[1] - origin[1])
            )
            if destination == origin:
                destination = hospitals[0] if origin != hospitals[0] else hospitals[1]

        self._mission_counter += 1
        mission = Mission(
            mission_id=f"M-{self._mission_counter:04d}",
            priority=priority,
            origin=origin,
            destination=destination,
        )

        vehicle_id = self.dispatch.create_mission(mission, self.sim_time)
        return mission.mission_id if vehicle_id else None

    def run(self, mission_schedule: list[tuple[float, dict]] | None = None) -> SimulationState:
        """
        Run the full simulation.

        mission_schedule: list of (time_s, mission_kwargs) to create missions at specific times.
        If None, generates random emergencies throughout the simulation.
        """
        if mission_schedule is None:
            mission_schedule = self._generate_random_schedule()

        schedule_idx = 0
        total_ticks = int(self.config.duration_s / self.config.tick_interval_s)

        for _ in range(total_ticks):
            # Create scheduled missions
            while (schedule_idx < len(mission_schedule)
                   and mission_schedule[schedule_idx][0] <= self.sim_time):
                _, kwargs = mission_schedule[schedule_idx]
                self.create_emergency(**kwargs)
                schedule_idx += 1

            self.tick()

        return self.get_state()

    def _generate_random_schedule(self) -> list[tuple[float, dict]]:
        """Generate a realistic random mission schedule."""
        schedule = []
        t = 30.0  # first mission after 30s

        while t < self.config.duration_s - 60:
            priority = Priority.P1 if random.random() < 0.3 else Priority.P2
            schedule.append((t, {"priority": priority}))
            # Next emergency in 30-180 seconds
            t += random.uniform(30, 180)

        return schedule

    def get_state(self) -> SimulationState:
        """Get current simulation snapshot."""
        kpis = self.dispatch.get_kpis()
        return SimulationState(
            sim_time=self.sim_time,
            tick=self.tick_count,
            missions_created=len(self.dispatch.missions),
            missions_completed=kpis.get("missions_completed", 0),
            missions_active=self.dispatch.get_active_missions_count(),
            civilian_vehicles=len(self.traffic_sim.vehicles),
            preemptions_total=kpis.get("total_preemptions", 0),
            avg_time_saved_pct=kpis.get("avg_time_saved_pct", 0),
        )

    def get_full_report(self) -> dict:
        """Generate a complete simulation report."""
        kpis = self.dispatch.get_kpis()
        network_stats = get_network_stats(self.network)
        light_stats = self.light_manager.get_stats()
        traffic_stats = self.traffic_sim.get_stats()
        log_summary = self.logger.summary()

        return {
            "simulation": {
                "duration_s": self.sim_time,
                "ticks": self.tick_count,
                "config": {
                    "grid_size": GRID_SIZE,
                    "tick_interval_s": self.config.tick_interval_s,
                    "num_ambulances": self.config.num_ambulances,
                },
            },
            "network": network_stats,
            "kpis": kpis,
            "traffic_lights": light_stats,
            "ambient_traffic": traffic_stats,
            "decisions": log_summary,
        }
