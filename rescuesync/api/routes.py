"""
FastAPI route handlers — REST endpoints + WebSocket.
"""

from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status

from rescuesync.api.models import (
    CorridorOut,
    EmergencyRequest,
    EmergencyResponse,
    KPIsOut,
    NetworkStateOut,
    IntersectionOut,
    PositionOut,
    VehicleOut,
)
from rescuesync.api.state import get_state, _build_realtime_frame
from rescuesync.models.types import MissionStatus, Priority

router = APIRouter()


# ── POST /api/emergency ───────────────────────────────────────────

@router.post(
    "/api/emergency",
    response_model=EmergencyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Trigger an emergency intervention",
    tags=["Emergency"],
)
async def create_emergency(req: EmergencyRequest):
    """
    Create a new emergency mission and compute the green corridor.

    - **priority**: 1 = P1 (cardiac arrest, critical trauma), 2 = P2 (standard)
    - **origin**: incident location on the grid (random if omitted)
    - **destination**: hospital / target (nearest hospital if omitted)

    Returns the mission ID, assigned vehicle, and full corridor path.
    """
    state = get_state()
    if not state.sim:
        raise HTTPException(503, "Simulation not running")

    origin = None
    destination = None
    if req.origin_row is not None and req.origin_col is not None:
        origin = (req.origin_row, req.origin_col)
    if req.destination_row is not None and req.destination_col is not None:
        destination = (req.destination_row, req.destination_col)

    priority = Priority(req.priority)

    async with state.lock:
        mission_id = state.sim.create_emergency(
            origin=origin,
            destination=destination,
            priority=priority,
        )

    if not mission_id:
        return EmergencyResponse(
            mission_id="",
            vehicle_assigned=None,
            corridor=None,
            message="No available vehicle — all units busy",
        )

    mission = state.sim.dispatch.missions.get(mission_id)
    if not mission:
        raise HTTPException(500, "Mission created but not found")

    corridor_out = None
    if mission.corridor:
        baseline = mission.baseline_time_s or 0
        eta = mission.eta_s or 0
        corridor_out = CorridorOut(
            mission_id=mission_id,
            priority=mission.priority.value,
            vehicle_id=mission.vehicle_id,
            status=mission.status.value,
            path=[PositionOut(row=n[0], col=n[1]) for n in mission.corridor],
            eta_s=eta,
            baseline_time_s=baseline,
            time_saved_s=round(baseline - eta, 1),
            preemptions_count=mission.preemptions_count,
            origin=PositionOut(row=mission.origin[0], col=mission.origin[1]),
            destination=PositionOut(row=mission.destination[0], col=mission.destination[1]),
        )

    return EmergencyResponse(
        mission_id=mission_id,
        vehicle_assigned=mission.vehicle_id,
        corridor=corridor_out,
        message=f"P{req.priority} mission dispatched — corridor active",
    )


# ── GET /api/corridors ────────────────────────────────────────────

@router.get(
    "/api/corridors",
    response_model=list[CorridorOut],
    summary="List all active corridors",
    tags=["Corridors"],
)
async def get_corridors():
    """Return all currently active green corridors with their paths and ETAs."""
    state = get_state()
    if not state.sim:
        raise HTTPException(503, "Simulation not running")

    result = []
    for mid, active in state.sim.dispatch.active_corridors.items():
        m = active.mission
        baseline = m.baseline_time_s or 0
        eta = m.eta_s or 0
        result.append(CorridorOut(
            mission_id=mid,
            priority=m.priority.value,
            vehicle_id=m.vehicle_id,
            status=m.status.value,
            path=[PositionOut(row=n[0], col=n[1]) for n in m.corridor],
            eta_s=eta,
            baseline_time_s=baseline,
            time_saved_s=round(baseline - eta, 1),
            preemptions_count=m.preemptions_count,
            origin=PositionOut(row=m.origin[0], col=m.origin[1]),
            destination=PositionOut(row=m.destination[0], col=m.destination[1]),
        ))
    return result


# ── GET /api/vehicles ─────────────────────────────────────────────

@router.get(
    "/api/vehicles",
    response_model=list[VehicleOut],
    summary="Get all vehicle positions and statuses",
    tags=["Vehicles"],
)
async def get_vehicles():
    """Return positions and operational status of all emergency vehicles."""
    state = get_state()
    if not state.sim:
        raise HTTPException(503, "Simulation not running")

    return [
        VehicleOut(
            vehicle_id=v.vehicle_id,
            name=v.name,
            position=PositionOut(row=v.position[0], col=v.position[1]),
            status=v.status.value,
            current_mission_id=v.current_mission_id,
        )
        for v in state.sim.dispatch.vehicles.values()
    ]


# ── GET /api/kpis ─────────────────────────────────────────────────

@router.get(
    "/api/kpis",
    response_model=KPIsOut,
    summary="Get performance KPIs",
    tags=["Analytics"],
)
async def get_kpis():
    """Return aggregate performance metrics — time saved, preemptions, response times."""
    state = get_state()
    if not state.sim:
        raise HTTPException(503, "Simulation not running")

    kpis = state.sim.dispatch.get_kpis()
    elapsed = time.time() - state.wall_start
    sim_time = state.sim.sim_time

    return KPIsOut(
        missions_completed=kpis.get("missions_completed", 0),
        missions_active=kpis.get("missions_active", 0),
        avg_time_saved_pct=round(kpis.get("avg_time_saved_pct", 0), 1),
        avg_response_time_s=round(kpis.get("avg_response_time_s", 0), 1),
        total_preemptions=kpis.get("total_preemptions", 0),
        total_red_lights_avoided=kpis.get("total_red_lights_avoided", 0),
        civilian_vehicles=len(state.sim.traffic_sim.vehicles),
        sim_time_s=round(sim_time, 1),
        sim_speed_factor=round(sim_time / elapsed, 0) if elapsed > 0 else 0,
    )


# ── GET /api/network ──────────────────────────────────────────────

@router.get(
    "/api/network",
    response_model=NetworkStateOut,
    summary="Get network state (traffic lights + corridors)",
    tags=["Network"],
)
async def get_network():
    """
    Return the current state of all 144 intersections:
    signal phases, preemption status, active corridor edges.
    """
    state = get_state()
    if not state.sim:
        raise HTTPException(503, "Simulation not running")

    sim = state.sim
    intersections = []
    for node_id, light in sim.light_manager.lights.items():
        # Dominant road type at this node (from any outgoing edge)
        road_type = "local"
        for _, _, data in sim.network.out_edges(node_id, data=True):
            road_type = data["segment"].road_type.value
            break

        intersections.append(IntersectionOut(
            row=node_id[0],
            col=node_id[1],
            phase=light.phase.value,
            preempted=light.preempted,
            road_type=road_type,
        ))

    corridor_edges = []
    for active in sim.dispatch.active_corridors.values():
        path = active.plan.path
        edge_list = [
            [PositionOut(row=path[i][0], col=path[i][1]),
             PositionOut(row=path[i+1][0], col=path[i+1][1])]
            for i in range(len(path) - 1)
        ]
        corridor_edges.extend(edge_list)

    return NetworkStateOut(
        intersections=intersections,
        total_intersections=len(intersections),
        active_corridors=len(sim.dispatch.active_corridors),
        corridor_edges=corridor_edges,
    )


# ── GET /api/missions ─────────────────────────────────────────────

@router.get(
    "/api/missions",
    summary="Mission history",
    tags=["Analytics"],
)
async def get_missions(limit: int = 20):
    """Return the last N missions with full metrics."""
    state = get_state()
    if not state.sim:
        raise HTTPException(503, "Simulation not running")

    missions = list(state.sim.dispatch.missions.values())
    missions.sort(key=lambda m: m.created_at_s, reverse=True)

    return [
        {
            "mission_id": m.mission_id,
            "priority": m.priority.value,
            "status": m.status.value,
            "vehicle_id": m.vehicle_id,
            "origin": {"row": m.origin[0], "col": m.origin[1]},
            "destination": {"row": m.destination[0], "col": m.destination[1]},
            "created_at_s": round(m.created_at_s, 1),
            "actual_time_s": round(m.actual_time_s, 1) if m.actual_time_s else None,
            "baseline_time_s": round(m.baseline_time_s, 1) if m.baseline_time_s else None,
            "time_saved_pct": round(
                ((m.baseline_time_s - m.actual_time_s) / m.baseline_time_s * 100), 1
            ) if m.baseline_time_s and m.actual_time_s else None,
            "preemptions": m.preemptions_count,
        }
        for m in missions[:limit]
    ]


# ── WebSocket /ws/realtime ────────────────────────────────────────

@router.websocket("/ws/realtime")
async def websocket_realtime(ws: WebSocket):
    """
    WebSocket endpoint — push real-time simulation state to the dashboard.

    On connect: sends full state snapshot.
    Every tick: sends updated vehicles, corridors, KPIs, and light states.
    """
    await ws.accept()
    state = get_state()
    state.ws_clients.add(ws)

    try:
        # Send immediate snapshot on connect
        frame = _build_realtime_frame(state)
        await ws.send_json(frame)

        # Keep connection alive — simulation loop handles pushes
        while True:
            try:
                await ws.receive_text()  # client can send ping/commands
            except WebSocketDisconnect:
                break
    finally:
        state.ws_clients.discard(ws)
