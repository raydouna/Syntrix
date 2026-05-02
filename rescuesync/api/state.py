"""
Shared simulation state for the API.

The simulation runs in a background asyncio task. The API endpoints read
from this shared state object (thread-safe via asyncio lock).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Optional

from rescuesync.core.simulation import Simulation, SimulationConfig


@dataclass
class SimState:
    """Shared mutable state between simulation loop and API handlers."""
    sim: Optional[Simulation] = None
    running: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    wall_start: float = field(default_factory=time.time)
    tick_count: int = 0
    ws_clients: set = field(default_factory=set)


# Singleton — imported by router modules
_state = SimState()


def get_state() -> SimState:
    return _state


async def start_simulation(config: Optional[SimulationConfig] = None):
    """Initialize and start the background simulation loop."""
    state = get_state()
    async with state.lock:
        state.sim = Simulation(config or SimulationConfig(
            tick_interval_s=1.0,
            duration_s=float("inf"),  # run indefinitely
            num_ambulances=8,
            start_hour=8,
        ))
        state.running = True
        state.wall_start = time.time()

    asyncio.create_task(_simulation_loop())


async def _simulation_loop():
    """Background task: advance the simulation every tick_interval seconds."""
    state = get_state()
    while state.running:
        async with state.lock:
            if state.sim:
                state.sim.tick()
                state.tick_count += 1

        # Push to all WebSocket clients
        if state.ws_clients:
            frame = _build_realtime_frame(state)
            dead = set()
            for ws in state.ws_clients:
                try:
                    await ws.send_json(frame)
                except Exception:
                    dead.add(ws)
            state.ws_clients -= dead

        await asyncio.sleep(
            state.sim.config.tick_interval_s if state.sim else 1.0
        )


def _build_realtime_frame(state: SimState) -> dict:
    """Build the realtime JSON frame for WebSocket broadcast."""
    sim = state.sim
    if not sim:
        return {}

    vehicles = []
    for v in sim.dispatch.vehicles.values():
        vehicles.append({
            "vehicle_id": v.vehicle_id,
            "name": v.name,
            "position": {"row": v.position[0], "col": v.position[1]},
            "status": v.status.value,
            "current_mission_id": v.current_mission_id,
        })

    corridors = []
    for mid, active in sim.dispatch.active_corridors.items():
        m = active.mission
        path = [{"row": n[0], "col": n[1]} for n in m.corridor]
        baseline = m.baseline_time_s or 0
        eta = m.eta_s or 0
        corridors.append({
            "mission_id": mid,
            "priority": m.priority.value,
            "vehicle_id": m.vehicle_id,
            "status": m.status.value,
            "path": path,
            "eta_s": eta,
            "baseline_time_s": baseline,
            "time_saved_s": baseline - eta,
            "preemptions_count": m.preemptions_count,
            "origin": {"row": m.origin[0], "col": m.origin[1]},
            "destination": {"row": m.destination[0], "col": m.destination[1]},
        })

    kpis = sim.dispatch.get_kpis()
    elapsed = time.time() - state.wall_start

    lights_preempted = [
        {"row": node[0], "col": node[1]}
        for node, light in sim.light_manager.lights.items()
        if light.preempted
    ]

    # Full light phase map for the grid (keyed "row,col")
    network_lights = {
        f"{node[0]},{node[1]}": {"phase": light.phase.value, "preempted": light.preempted}
        for node, light in sim.light_manager.lights.items()
    }

    return {
        "ts": sim.sim_time,
        "vehicles": vehicles,
        "corridors": corridors,
        "network_lights": network_lights,
        "kpis": {
            "missions_completed": kpis.get("missions_completed", 0),
            "missions_active": kpis.get("missions_active", 0),
            "avg_time_saved_pct": round(kpis.get("avg_time_saved_pct", 0), 1),
            "avg_response_time_s": round(kpis.get("avg_response_time_s", 0), 1),
            "total_preemptions": kpis.get("total_preemptions", 0),
            "total_red_lights_avoided": kpis.get("total_red_lights_avoided", 0),
            "civilian_vehicles": len(sim.traffic_sim.vehicles),
            "sim_time_s": sim.sim_time,
            "sim_speed_factor": round(sim.sim_time / elapsed, 0) if elapsed > 0 else 0,
        },
        "lights_preempted": lights_preempted,
    }
