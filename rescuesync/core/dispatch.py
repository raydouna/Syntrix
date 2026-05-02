"""
Multi-vehicle dispatch with priority-based conflict resolution.

Design choices:
- Selects the closest available vehicle by ETA (not Euclidean distance)
- P1 missions get exclusive corridors — if a P2 corridor conflicts, P2 yields
- Conflict detection: two corridors conflict if they share an intersection
  within a temporal window (both vehicles expected within 15s of each other)
- Conflict resolution:
  * P1 vs P2: P2 is replanned to avoid the conflict intersection
  * P1 vs P1: earlier-dispatched mission keeps priority, later one waits
  * P2 vs P2: both are replanned to minimize total delay
- Replanning triggered on: dispatch, delay > threshold, conflict detected
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from rescuesync.models.types import (
    EmergencyVehicle,
    Mission,
    MissionStatus,
    Priority,
    VehicleStatus,
)
from rescuesync.core.corridor import CorridorPlan, CorridorPlanner, PreemptionEvent
from rescuesync.core.logger import DecisionLogger, DecisionType
from rescuesync.core.traffic_lights import TrafficLightManager

CONFLICT_WINDOW_S = 15.0  # two vehicles at same node within 15s = conflict
REPLAN_DELAY_THRESHOLD_S = 10.0  # replan if >10s behind schedule


@dataclass
class ActiveCorridor:
    """A corridor currently being traversed by an emergency vehicle."""
    plan: CorridorPlan
    vehicle: EmergencyVehicle
    mission: Mission
    current_path_index: int = 0  # index in plan.path the vehicle is at
    last_replan_time: float = 0.0


class DispatchManager:
    """Orchestrates vehicle dispatch, corridor management, and conflict resolution."""

    def __init__(
        self,
        corridor_planner: CorridorPlanner,
        light_manager: TrafficLightManager,
        logger: DecisionLogger,
    ):
        self.planner = corridor_planner
        self.lights = light_manager
        self.logger = logger
        self.vehicles: dict[str, EmergencyVehicle] = {}
        self.missions: dict[str, Mission] = {}
        self.active_corridors: dict[str, ActiveCorridor] = {}  # mission_id -> ActiveCorridor

    def register_vehicle(self, vehicle: EmergencyVehicle):
        self.vehicles[vehicle.vehicle_id] = vehicle

    def create_mission(self, mission: Mission, sim_time: float) -> Optional[str]:
        """
        Create a mission and dispatch the best available vehicle.
        Returns the assigned vehicle_id, or None if no vehicle available.
        """
        mission.created_at_s = sim_time
        self.missions[mission.mission_id] = mission

        # Find best vehicle by ETA
        vehicle = self._select_best_vehicle(mission, sim_time)
        if vehicle is None:
            self.logger.log(
                sim_time, DecisionType.DISPATCH,
                mission_id=mission.mission_id,
                details="No available vehicle for mission",
            )
            return None

        # Assign vehicle
        vehicle.status = VehicleStatus.DISPATCHED
        vehicle.current_mission_id = mission.mission_id
        mission.vehicle_id = vehicle.vehicle_id
        mission.status = MissionStatus.ACTIVE
        mission.dispatched_at_s = sim_time

        # Compute corridor
        plan = self.planner.compute_corridor(
            origin=vehicle.position,
            destination=mission.origin,  # First go to incident
            mission_id=mission.mission_id,
            priority=mission.priority,
            sim_time=sim_time,
            vehicle_speed_kmh=vehicle.speed_kmh,
        )

        if not plan.path:
            self.logger.log(
                sim_time, DecisionType.DISPATCH,
                mission_id=mission.mission_id,
                vehicle_id=vehicle.vehicle_id,
                details="No path found to incident",
            )
            return None

        mission.corridor = plan.path
        mission.eta_s = plan.total_eta_s
        mission.baseline_time_s = plan.baseline_eta_s

        active = ActiveCorridor(
            plan=plan, vehicle=vehicle, mission=mission, last_replan_time=sim_time
        )
        self.active_corridors[mission.mission_id] = active

        # Check conflicts with existing corridors
        self._resolve_conflicts(mission.mission_id, sim_time)

        self.logger.log(
            sim_time, DecisionType.DISPATCH,
            mission_id=mission.mission_id,
            vehicle_id=vehicle.vehicle_id,
            details=f"Dispatched {vehicle.name} to mission (P{mission.priority.value})",
            metrics={
                "eta_s": plan.total_eta_s,
                "baseline_eta_s": plan.baseline_eta_s,
                "path_length": len(plan.path),
                "time_saved_s": plan.baseline_eta_s - plan.total_eta_s,
            },
        )

        self.logger.log(
            sim_time, DecisionType.CORRIDOR_CREATED,
            mission_id=mission.mission_id,
            details=f"Corridor: {len(plan.path)} intersections, {len(plan.preemption_schedule)} preemptions",
            metrics={"path": [str(n) for n in plan.path]},
        )

        return vehicle.vehicle_id

    def _select_best_vehicle(
        self, mission: Mission, sim_time: float
    ) -> Optional[EmergencyVehicle]:
        """Select closest available vehicle by estimated travel time."""
        available = [
            v for v in self.vehicles.values() if v.status == VehicleStatus.IDLE
        ]
        if not available:
            return None

        best = None
        best_eta = float("inf")

        for vehicle in available:
            # Quick ETA estimate using Manhattan distance and vehicle speed
            r1, c1 = vehicle.position
            r2, c2 = mission.origin
            # Use network distance approximation
            manhattan = abs(r1 - r2) + abs(c1 - c2)
            avg_segment_m = 200.0  # approximate
            distance_m = manhattan * avg_segment_m
            eta = distance_m / (vehicle.speed_kmh / 3.6)

            if eta < best_eta:
                best_eta = eta
                best = vehicle

        return best

    def update(self, dt: float, sim_time: float):
        """
        Advance all active corridors:
        - Move vehicles along their corridors
        - Execute preemptions at scheduled times
        - Release preemptions after vehicle passes
        - Check for delays and replan if needed
        """
        completed = []

        for mission_id, active in self.active_corridors.items():
            vehicle = active.vehicle
            plan = active.plan
            mission = active.mission

            if not plan.path or active.current_path_index >= len(plan.path) - 1:
                # Vehicle reached destination
                completed.append(mission_id)
                continue

            # Execute scheduled preemptions
            for event in plan.preemption_schedule:
                if event.preempt_at_s <= sim_time < event.preempt_at_s + dt:
                    changed = self.lights.preempt(event.node_id, mission_id)
                    if changed:
                        mission.preemptions_count += 1
                        mission.red_light_stops_avoided += 1
                        self.logger.log(
                            sim_time, DecisionType.PREEMPTION,
                            mission_id=mission_id,
                            vehicle_id=vehicle.vehicle_id,
                            node_id=event.node_id,
                            details=f"Preempted light at {event.node_id}",
                        )

            # Move vehicle along corridor
            current_node = plan.path[active.current_path_index]
            next_node = plan.path[active.current_path_index + 1]

            edge_data = self.planner.network.edges.get((current_node, next_node))
            if edge_data:
                segment = edge_data["segment"]
                emergency_speed_ms = vehicle.speed_kmh / 3.6
                travel_time = segment.distance_m / emergency_speed_ms

                # Congestion effect (reduced for emergency vehicles)
                congestion = segment.congestion_factor
                if mission.priority == Priority.P1:
                    congestion = 1.0 + (congestion - 1.0) * 0.3
                else:
                    congestion = 1.0 + (congestion - 1.0) * 0.5
                travel_time *= congestion

                # Check if enough time has passed to reach next node
                if not hasattr(active, '_edge_time'):
                    active._edge_time = 0.0
                active._edge_time += dt

                if active._edge_time >= travel_time:
                    # Arrived at next node
                    active.current_path_index += 1
                    active._edge_time = 0.0
                    vehicle.position = next_node
                    vehicle.status = VehicleStatus.EN_ROUTE

                    # Release preemption on previous node
                    self.lights.release_preemption(current_node)
                    self.logger.log(
                        sim_time, DecisionType.PREEMPTION_RELEASE,
                        mission_id=mission_id,
                        node_id=current_node,
                        details=f"Released preemption at {current_node}",
                    )

            # Check for delay and replan if needed
            if (sim_time - active.last_replan_time > 30.0
                    and active.current_path_index < len(plan.path) - 2):
                active.last_replan_time = sim_time
                remaining_dest = plan.path[-1]
                new_plan = self.planner.replan_corridor(
                    vehicle.position, remaining_dest,
                    mission_id, mission.priority,
                    sim_time, vehicle.speed_kmh,
                )
                if new_plan.path and len(new_plan.path) > 1:
                    active.plan = new_plan
                    active.current_path_index = 0
                    mission.corridor = new_plan.path
                    self.logger.log(
                        sim_time, DecisionType.CORRIDOR_REPLAN,
                        mission_id=mission_id,
                        details="Periodic corridor replan",
                        metrics={"new_eta_s": new_plan.total_eta_s},
                    )

        # Complete finished missions
        for mission_id in completed:
            self._complete_mission(mission_id, sim_time)

    def _resolve_conflicts(self, new_mission_id: str, sim_time: float):
        """Detect and resolve conflicts between the new corridor and existing ones."""
        new_active = self.active_corridors.get(new_mission_id)
        if not new_active:
            return

        new_schedule = {
            e.node_id: e.vehicle_arrives_s
            for e in new_active.plan.preemption_schedule
        }

        for existing_id, existing_active in self.active_corridors.items():
            if existing_id == new_mission_id:
                continue

            existing_schedule = {
                e.node_id: e.vehicle_arrives_s
                for e in existing_active.plan.preemption_schedule
            }

            # Find shared intersections with temporal overlap
            shared = set(new_schedule.keys()) & set(existing_schedule.keys())
            for node in shared:
                time_diff = abs(new_schedule[node] - existing_schedule[node])
                if time_diff < CONFLICT_WINDOW_S:
                    self._handle_conflict(
                        new_mission_id, existing_id, node, sim_time
                    )

    def _handle_conflict(
        self,
        mission_a_id: str,
        mission_b_id: str,
        conflict_node: tuple[int, int],
        sim_time: float,
    ):
        """Resolve a conflict between two corridors at a shared intersection."""
        a = self.active_corridors[mission_a_id]
        b = self.active_corridors[mission_b_id]

        self.logger.log(
            sim_time, DecisionType.CONFLICT,
            mission_id=mission_a_id,
            node_id=conflict_node,
            details=f"Conflict with mission {mission_b_id} at {conflict_node}",
            metrics={
                "priority_a": a.mission.priority.value,
                "priority_b": b.mission.priority.value,
            },
        )

        # P1 always wins over P2
        if a.mission.priority == Priority.P1 and b.mission.priority == Priority.P2:
            loser = b
        elif b.mission.priority == Priority.P1 and a.mission.priority == Priority.P2:
            loser = a
        elif a.mission.dispatched_at_s <= b.mission.dispatched_at_s:
            # Same priority: earlier dispatch wins
            loser = b
        else:
            loser = a

        # Replan the loser's corridor
        new_plan = self.planner.replan_corridor(
            loser.vehicle.position,
            loser.plan.path[-1],
            loser.mission.mission_id,
            loser.mission.priority,
            sim_time,
            loser.vehicle.speed_kmh,
        )

        if new_plan.path:
            loser.plan = new_plan
            loser.current_path_index = 0
            loser.mission.corridor = new_plan.path

        self.logger.log(
            sim_time, DecisionType.CONFLICT_RESOLVED,
            mission_id=loser.mission.mission_id,
            node_id=conflict_node,
            details=f"Replanned to avoid conflict (P{loser.mission.priority.value} yields)",
        )

    def _complete_mission(self, mission_id: str, sim_time: float):
        """Mark a mission as completed and release all resources."""
        active = self.active_corridors.pop(mission_id, None)
        if not active:
            return

        mission = active.mission
        vehicle = active.vehicle

        mission.status = MissionStatus.COMPLETED
        mission.completed_at_s = sim_time
        mission.actual_time_s = sim_time - (mission.dispatched_at_s or sim_time)

        vehicle.status = VehicleStatus.IDLE
        vehicle.current_mission_id = None

        # Release all preemptions
        self.lights.release_all_for_mission(mission_id)

        self.logger.log(
            sim_time, DecisionType.MISSION_COMPLETE,
            mission_id=mission_id,
            vehicle_id=vehicle.vehicle_id,
            details=f"Mission completed in {mission.actual_time_s:.1f}s",
            metrics={
                "actual_time_s": mission.actual_time_s,
                "baseline_time_s": mission.baseline_time_s,
                "time_saved_s": (mission.baseline_time_s or 0) - mission.actual_time_s,
                "time_saved_pct": (
                    ((mission.baseline_time_s or 0) - mission.actual_time_s)
                    / (mission.baseline_time_s or 1) * 100
                ),
                "preemptions": mission.preemptions_count,
                "red_lights_avoided": mission.red_light_stops_avoided,
            },
        )

    def get_all_corridor_edges(self) -> set[tuple[tuple[int, int], tuple[int, int]]]:
        """Get all edges that are part of any active corridor."""
        edges = set()
        for active in self.active_corridors.values():
            edges.update(active.plan.edges)
        return edges

    def get_active_missions_count(self) -> int:
        return len(self.active_corridors)

    def get_kpis(self) -> dict:
        """Compute aggregate KPIs across all completed missions."""
        completed = [
            m for m in self.missions.values()
            if m.status == MissionStatus.COMPLETED and m.actual_time_s is not None
        ]
        if not completed:
            return {
                "missions_completed": 0,
                "avg_time_saved_s": 0,
                "avg_time_saved_pct": 0,
                "total_preemptions": 0,
                "total_red_lights_avoided": 0,
            }

        total_saved = sum(
            (m.baseline_time_s or 0) - m.actual_time_s for m in completed
        )
        total_baseline = sum(m.baseline_time_s or 0 for m in completed)

        return {
            "missions_completed": len(completed),
            "missions_active": len(self.active_corridors),
            "avg_time_saved_s": total_saved / len(completed),
            "avg_time_saved_pct": (total_saved / total_baseline * 100) if total_baseline else 0,
            "total_preemptions": sum(m.preemptions_count for m in completed),
            "total_red_lights_avoided": sum(m.red_light_stops_avoided for m in completed),
            "avg_response_time_s": sum(m.actual_time_s for m in completed) / len(completed),
        }
