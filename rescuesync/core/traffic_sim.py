"""
Ambient traffic simulation — civilian vehicles creating realistic congestion.

Design choices:
- Vehicles are spawned stochastically at network edges, routed to random destinations
- Spawn rate varies by time of day (peak = 3x more vehicles)
- Vehicles respect traffic lights (stop at red, go on green)
- They occupy capacity on road segments, affecting congestion via BPR formula
- When an emergency corridor is active, civilians on corridor edges "pull over"
  (modeled as temporarily reduced capacity usage on those edges)
- Simple tick-based movement: each tick, vehicles advance along their route
"""

from __future__ import annotations

import random
from typing import Optional

import networkx as nx

from rescuesync.models.types import CivilianVehicle, LightPhase, RoadSegment

# Vehicles spawned per tick at different times of day
SPAWN_RATES = {
    "peak": 8,     # rush hour: lots of new vehicles
    "normal": 4,
    "night": 1,
}

MAX_CIVILIAN_VEHICLES = 800  # cap to keep simulation performant


class AmbientTrafficSimulator:
    """Manages civilian vehicle movement across the network."""

    def __init__(self, network: nx.DiGraph, light_manager):
        self.network = network
        self.light_manager = light_manager
        self.vehicles: dict[str, CivilianVehicle] = {}
        self._edge_nodes = self._find_edge_nodes()
        self._active_corridors: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    def _find_edge_nodes(self) -> list[tuple[int, int]]:
        """Find nodes on the grid perimeter — spawn/despawn points."""
        from rescuesync.core.network import GRID_SIZE
        edges = set()
        for i in range(GRID_SIZE):
            edges.update([(0, i), (GRID_SIZE - 1, i), (i, 0), (i, GRID_SIZE - 1)])
        return list(edges)

    def set_active_corridors(self, corridor_edges: set[tuple[tuple[int, int], tuple[int, int]]]):
        """Update which edges are emergency corridors (civilians yield)."""
        self._active_corridors = corridor_edges

    def update(self, dt: float, sim_time: float, time_period: str):
        """Advance all civilian vehicles by one tick."""
        self._spawn_vehicles(time_period)
        self._move_vehicles(dt)
        self._update_edge_occupancy()

    def _spawn_vehicles(self, time_period: str):
        """Spawn new civilian vehicles at network edges."""
        if len(self.vehicles) >= MAX_CIVILIAN_VEHICLES:
            return

        count = SPAWN_RATES.get(time_period, 4)
        for _ in range(count):
            if len(self.vehicles) >= MAX_CIVILIAN_VEHICLES:
                break
            origin = random.choice(self._edge_nodes)
            destination = random.choice(self._edge_nodes)
            if origin == destination:
                continue

            try:
                route = nx.shortest_path(
                    self.network, origin, destination, weight="weight"
                )
            except nx.NetworkXNoPath:
                continue

            if len(route) < 2:
                continue

            vehicle = CivilianVehicle(
                current_edge=(route[0], route[1]),
                route=route,
                progress=0.0,
            )
            self.vehicles[vehicle.vehicle_id] = vehicle

    def _move_vehicles(self, dt: float):
        """Move each civilian vehicle along its route."""
        to_remove = []

        for vid, vehicle in self.vehicles.items():
            if not vehicle.route or len(vehicle.route) < 2:
                to_remove.append(vid)
                continue

            current_node = vehicle.route[0]
            next_node = vehicle.route[1]

            # Check traffic light at next intersection
            if not self.light_manager.is_green(next_node):
                vehicle.waiting_at_red = True
                continue
            vehicle.waiting_at_red = False

            # Check if on emergency corridor — slow down (yield)
            edge = (current_node, next_node)
            if edge in self._active_corridors:
                speed_factor = 0.3  # civilians slow to 30% on corridor
            else:
                speed_factor = 1.0

            # Get segment travel time
            edge_data = self.network.edges.get(edge)
            if edge_data is None:
                to_remove.append(vid)
                continue

            segment: RoadSegment = edge_data["segment"]
            travel_time = segment.actual_travel_time_s

            # Advance progress
            if travel_time > 0:
                vehicle.progress += (dt / travel_time) * speed_factor

            # Arrived at next node?
            if vehicle.progress >= 1.0:
                vehicle.route.pop(0)
                vehicle.progress = 0.0

                if len(vehicle.route) < 2:
                    to_remove.append(vid)
                else:
                    vehicle.current_edge = (vehicle.route[0], vehicle.route[1])

        for vid in to_remove:
            del self.vehicles[vid]

    def _update_edge_occupancy(self):
        """Update vehicle counts on each road segment."""
        # Reset all
        for edge in self.network.edges:
            self.network.edges[edge]["segment"].current_vehicles = 0

        # Count vehicles per edge
        for vehicle in self.vehicles.values():
            if vehicle.current_edge:
                edge_data = self.network.edges.get(vehicle.current_edge)
                if edge_data:
                    edge_data["segment"].current_vehicles += 1

    def get_stats(self) -> dict:
        return {
            "total_civilians": len(self.vehicles),
            "waiting_at_red": sum(1 for v in self.vehicles.values() if v.waiting_at_red),
            "on_corridor": sum(
                1 for v in self.vehicles.values()
                if v.current_edge in self._active_corridors
            ),
        }
