"""
Green corridor algorithm — computes optimal path and preempts traffic lights.

Design choices:
- Uses time-dependent Dijkstra: edge weights account for current congestion
  AND predicted wait time at the next traffic light
- Temporal windows: for each intersection on the corridor, we compute the
  expected arrival time and schedule the preemption slightly before arrival
- Replanification every N seconds or on event (delay detected, conflict)
- Two corridor modes:
  * P1 (exclusive): full preemption, civilians must yield, lights forced green
  * P2 (shared): preemption with softer timing, civilians slow but don't stop
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

import networkx as nx

from rescuesync.models.types import Priority, RoadSegment


@dataclass
class CorridorPlan:
    """A computed green corridor with temporal windows."""
    mission_id: str
    priority: Priority
    path: list[tuple[int, int]]
    preemption_schedule: list[PreemptionEvent] = field(default_factory=list)
    total_eta_s: float = 0.0
    baseline_eta_s: float = 0.0  # ETA without any preemption (for comparison)
    edges: set[tuple[tuple[int, int], tuple[int, int]]] = field(default_factory=set)


@dataclass
class PreemptionEvent:
    """When and where to preempt a traffic light."""
    node_id: tuple[int, int]
    preempt_at_s: float       # simulation time to send preemption
    vehicle_arrives_s: float  # when vehicle expected at this intersection
    hold_duration_s: float    # how long to hold green after arrival


PREEMPT_LEAD_TIME_S = 8.0   # preempt 8s before vehicle arrives
HOLD_AFTER_PASS_S = 5.0     # hold green 5s after vehicle passes


class CorridorPlanner:
    """Computes optimal corridors and preemption schedules."""

    def __init__(self, network: nx.DiGraph, light_manager):
        self.network = network
        self.light_manager = light_manager

    def compute_corridor(
        self,
        origin: tuple[int, int],
        destination: tuple[int, int],
        mission_id: str,
        priority: Priority,
        sim_time: float,
        vehicle_speed_kmh: float = 60.0,
    ) -> CorridorPlan:
        """
        Compute the optimal green corridor from origin to destination.

        Uses time-dependent shortest path that accounts for:
        1. Current road congestion (BPR-adjusted travel times)
        2. Traffic light wait times at each intersection
        3. Emergency vehicle speed (faster than civilians)
        """
        # Compute path with congestion-aware weights
        path = self._time_dependent_shortest_path(
            origin, destination, sim_time, vehicle_speed_kmh, priority
        )

        if not path:
            return CorridorPlan(mission_id=mission_id, priority=priority, path=[])

        # Compute preemption schedule along the path
        schedule, total_eta = self._build_preemption_schedule(
            path, sim_time, vehicle_speed_kmh, mission_id, priority
        )

        # Compute baseline ETA (no preemption, normal speed)
        baseline = self._compute_baseline_eta(path)

        # Build edge set for corridor
        edges = set()
        for i in range(len(path) - 1):
            edges.add((path[i], path[i + 1]))

        return CorridorPlan(
            mission_id=mission_id,
            priority=priority,
            path=path,
            preemption_schedule=schedule,
            total_eta_s=total_eta,
            baseline_eta_s=baseline,
            edges=edges,
        )

    def _time_dependent_shortest_path(
        self,
        origin: tuple[int, int],
        destination: tuple[int, int],
        sim_time: float,
        vehicle_speed_kmh: float,
        priority: Priority,
    ) -> list[tuple[int, int]]:
        """Dijkstra with time-dependent edge costs."""
        # dist[node] = (cost, arrival_time)
        dist: dict[tuple[int, int], float] = {origin: 0.0}
        arrival: dict[tuple[int, int], float] = {origin: sim_time}
        prev: dict[tuple[int, int], tuple[int, int] | None] = {origin: None}
        heap = [(0.0, origin)]

        while heap:
            cost, current = heapq.heappop(heap)
            if current == destination:
                break
            if cost > dist.get(current, float("inf")):
                continue

            current_arrival = arrival[current]

            for neighbor in self.network.successors(current):
                edge_data = self.network.edges[current, neighbor]
                segment: RoadSegment = edge_data["segment"]

                # Emergency vehicle travel time on this segment
                emergency_speed_ms = vehicle_speed_kmh / 3.6
                travel_time = segment.distance_m / emergency_speed_ms

                # Add congestion penalty (reduced for P1 — civilians yield more)
                congestion = segment.congestion_factor
                if priority == Priority.P1:
                    congestion = 1.0 + (congestion - 1.0) * 0.3  # 70% congestion reduction
                else:
                    congestion = 1.0 + (congestion - 1.0) * 0.5  # 50% reduction

                travel_time *= congestion

                # Add traffic light wait penalty (without preemption, for path selection)
                light_wait = self.light_manager.time_until_green(
                    neighbor, current_arrival + travel_time
                )
                # With preemption, we'll clear the light — but heavier intersections
                # still cost a tiny penalty (transition time)
                transition_penalty = 2.0 if light_wait > 0 else 0.0

                total_cost = cost + travel_time + transition_penalty
                neighbor_arrival = current_arrival + travel_time + transition_penalty

                if total_cost < dist.get(neighbor, float("inf")):
                    dist[neighbor] = total_cost
                    arrival[neighbor] = neighbor_arrival
                    prev[neighbor] = current
                    heapq.heappush(heap, (total_cost, neighbor))

        # Reconstruct path
        if destination not in prev:
            return []

        path = []
        node = destination
        while node is not None:
            path.append(node)
            node = prev[node]
        path.reverse()
        return path

    def _build_preemption_schedule(
        self,
        path: list[tuple[int, int]],
        sim_time: float,
        vehicle_speed_kmh: float,
        mission_id: str,
        priority: Priority,
    ) -> tuple[list[PreemptionEvent], float]:
        """Build the temporal preemption schedule along the corridor."""
        schedule = []
        current_time = sim_time
        emergency_speed_ms = vehicle_speed_kmh / 3.6

        for i in range(1, len(path)):
            prev_node = path[i - 1]
            curr_node = path[i]

            edge_data = self.network.edges[prev_node, curr_node]
            segment: RoadSegment = edge_data["segment"]

            travel_time = segment.distance_m / emergency_speed_ms
            arrival_time = current_time + travel_time

            # Schedule preemption before vehicle arrives
            preempt_time = max(sim_time, arrival_time - PREEMPT_LEAD_TIME_S)

            hold_duration = HOLD_AFTER_PASS_S
            if priority == Priority.P1:
                hold_duration = HOLD_AFTER_PASS_S + 3.0  # P1 holds longer

            schedule.append(PreemptionEvent(
                node_id=curr_node,
                preempt_at_s=preempt_time,
                vehicle_arrives_s=arrival_time,
                hold_duration_s=hold_duration,
            ))

            current_time = arrival_time

        total_eta = current_time - sim_time
        return schedule, total_eta

    def _compute_baseline_eta(self, path: list[tuple[int, int]]) -> float:
        """Compute ETA without any preemption (normal civilian speed + red lights)."""
        total = 0.0
        for i in range(1, len(path)):
            edge_data = self.network.edges[path[i - 1], path[i]]
            segment: RoadSegment = edge_data["segment"]
            # Use actual travel time (with congestion) + average red light wait
            total += segment.actual_travel_time_s
            # On average, a vehicle waits half a red phase
            light = self.light_manager.lights.get(path[i])
            if light:
                red_duration = light.cycle_time_s - light.green_duration_s - light.amber_duration_s
                avg_wait = red_duration * 0.5  # 50% chance of hitting red
                total += avg_wait
        return total

    def replan_corridor(
        self,
        current_position: tuple[int, int],
        destination: tuple[int, int],
        mission_id: str,
        priority: Priority,
        sim_time: float,
        vehicle_speed_kmh: float = 60.0,
    ) -> CorridorPlan:
        """Recompute corridor from current vehicle position (reactive replanning)."""
        return self.compute_corridor(
            current_position, destination, mission_id, priority,
            sim_time, vehicle_speed_kmh,
        )
