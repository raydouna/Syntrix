"""
Traffic light controller — manages signal phases across the network.

Design choices:
- Each intersection has independent light state with configurable cycle times
- Cycle times vary by intersection type and time of day:
  * Arterial crossings: 120s cycle (more green time on main road)
  * Collector crossings: 90s cycle
  * Local intersections: 60s cycle
- Time-of-day profiles: peak hours get longer cycles on arterials
- Green wave coordination via offsets on arterial corridors
- Preemption: emergency can force any light to green instantly
- Preemption clears automatically when the vehicle passes
"""

from __future__ import annotations

from rescuesync.models.types import LightPhase, TrafficLightState
from rescuesync.core.network import ARTERIAL_INDICES

# Time-of-day multipliers for cycle duration (hour -> multiplier)
PEAK_HOURS = {7, 8, 9, 17, 18, 19}  # morning and evening rush
TIME_OF_DAY_MULTIPLIER = {
    "peak": 1.3,     # longer cycles during rush hour
    "normal": 1.0,
    "night": 0.7,    # shorter cycles at night (less traffic)
}


def get_time_period(hour: int) -> str:
    if hour in PEAK_HOURS:
        return "peak"
    if 22 <= hour or hour < 6:
        return "night"
    return "normal"


class TrafficLightManager:
    """Manages all traffic lights in the network."""

    def __init__(self, network):
        self.network = network
        self.lights: dict[tuple[int, int], TrafficLightState] = {}
        self._init_lights()

    def _init_lights(self):
        """Initialize traffic lights for every intersection."""
        for node_id in self.network.nodes:
            data = self.network.nodes[node_id]["data"]
            r, c = node_id

            # Determine cycle parameters based on intersection type
            if data.is_arterial_crossing:
                cycle = 120.0
                green = 55.0  # arterials get more green
            elif r in ARTERIAL_INDICES or c in ARTERIAL_INDICES:
                cycle = 90.0
                green = 40.0
            else:
                cycle = 60.0
                green = 25.0

            # Green wave offset: stagger along arterial rows/cols
            # so a vehicle at speed limit hits successive greens
            offset = (r + c) * 5.0 % cycle

            self.lights[node_id] = TrafficLightState(
                node_id=node_id,
                phase=LightPhase.RED,
                cycle_time_s=cycle,
                green_duration_s=green,
                amber_duration_s=4.0,
                offset_s=offset,
            )

    def update(self, dt: float, sim_time: float):
        """Advance all traffic lights by dt seconds."""
        hour = int((sim_time / 3600) % 24)
        period = get_time_period(hour)
        multiplier = TIME_OF_DAY_MULTIPLIER[period]

        for node_id, light in self.lights.items():
            if light.preempted:
                # Preempted lights stay green — don't cycle
                continue

            # Effective cycle with time-of-day adjustment
            effective_cycle = light.cycle_time_s * multiplier
            effective_green = light.green_duration_s * multiplier

            # Calculate position in cycle (accounting for offset)
            cycle_pos = (sim_time + light.offset_s) % effective_cycle

            # Determine phase from cycle position
            if cycle_pos < effective_green:
                light.phase = LightPhase.GREEN
            elif cycle_pos < effective_green + light.amber_duration_s:
                light.phase = LightPhase.AMBER
            else:
                light.phase = LightPhase.RED

            light.time_in_phase_s += dt

    def preempt(self, node_id: tuple[int, int], mission_id: str) -> bool:
        """
        Force a traffic light to green for an emergency vehicle.
        Returns True if the light was changed (was not already green/preempted).
        """
        light = self.lights.get(node_id)
        if light is None:
            return False

        was_already_green = light.phase == LightPhase.GREEN and not light.preempted
        light.phase = LightPhase.GREEN
        light.preempted = True
        light.preempted_by = mission_id
        return not was_already_green

    def release_preemption(self, node_id: tuple[int, int]):
        """Release preemption — light returns to normal cycling."""
        light = self.lights.get(node_id)
        if light is None:
            return
        light.preempted = False
        light.preempted_by = None

    def release_all_for_mission(self, mission_id: str):
        """Release all preemptions held by a specific mission."""
        for light in self.lights.values():
            if light.preempted_by == mission_id:
                light.preempted = False
                light.preempted_by = None

    def get_phase(self, node_id: tuple[int, int]) -> LightPhase:
        """Get current phase of a traffic light."""
        light = self.lights.get(node_id)
        return light.phase if light else LightPhase.RED

    def is_green(self, node_id: tuple[int, int]) -> bool:
        return self.get_phase(node_id) == LightPhase.GREEN

    def time_until_green(self, node_id: tuple[int, int], sim_time: float) -> float:
        """Estimate seconds until next green phase (0 if already green)."""
        light = self.lights.get(node_id)
        if light is None:
            return 0.0
        if light.phase == LightPhase.GREEN or light.preempted:
            return 0.0

        cycle_pos = (sim_time + light.offset_s) % light.cycle_time_s
        if cycle_pos < light.green_duration_s:
            return 0.0  # already in green window
        # Time until next cycle starts (which begins with green)
        return light.cycle_time_s - cycle_pos

    def get_stats(self) -> dict:
        """Return current light statistics."""
        phases = {"green": 0, "amber": 0, "red": 0}
        preempted = 0
        for light in self.lights.values():
            phases[light.phase.value] += 1
            if light.preempted:
                preempted += 1
        return {"phases": phases, "preempted_count": preempted}
