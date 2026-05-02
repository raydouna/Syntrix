# RescueSync — Claude Code Guide

## Project
AI-powered emergency vehicle corridor orchestration system. Creates dynamic green corridors for ambulances by preempting traffic lights.

## Stack
- **Core Engine**: Python 3.11+ / NetworkX / custom algorithms
- **API**: FastAPI + WebSocket (Module 3 — DONE)
- **Frontend**: React dashboard (Module 4 — DONE)
- **Protocols**: NTCIP 1202, OCIT, ETSI SPAT-EM (Module 2 — DONE)
- **Infra**: Docker, PostgreSQL, Redis

## Architecture
```
rescuesync/
  core/           # Simulation engine (Module 1 — DONE)
    network.py      # 12x12 urban grid (NetworkX directed graph)
    traffic_lights.py  # Signal phase management + preemption
    traffic_sim.py     # Ambient civilian traffic (BPR congestion model)
    corridor.py        # Green corridor algorithm (time-dependent Dijkstra)
    dispatch.py        # Multi-vehicle dispatch + P1/P2 conflict resolution
    logger.py          # Structured decision audit trail
    simulation.py      # Orchestrator tying everything together
  models/
    types.py          # All data types (Pydantic-free dataclasses)
  protocols/        # Protocol abstraction layer (Module 2 — DONE)
    base.py           # Abstract TrafficController interface + ControllerNetwork
    simulated.py      # SimulatedController (wraps TrafficLightManager)
    ntcip.py          # NTCIPController (SNMP-based, NTCIP 1202 v2)
    ocit.py           # OCITController (TCP binary, OCIT-C v2.0)
    spat.py           # SPATController (UDP V2X, ETSI SPAT-EM)
    factory.py        # ControllerFactory + NetworkConfig + presets
  api/              # FastAPI endpoints (Module 3 — DONE)
    app.py            # FastAPI app factory + lifespan + security middleware
    routes.py         # REST endpoints + WebSocket
    state.py          # Shared sim state + background loop
    models.py         # Pydantic request/response schemas
    security_routes.py  # Auth, audit, GDPR, degraded mode endpoints
  dashboard/          # React investor dashboard (Module 4 — DONE)
    src/
      components/     # CityGrid, KPIPanel, MissionList, Header
      hooks/          # useSimulation (WebSocket + REST)
  security/           # Security & compliance layer (Module 5 — DONE)
    auth.py           # JWT HS256 + role hierarchy (api_client/operator/city_admin)
    crypto.py         # AES-256-GCM encryption, PBKDF2-SHA256 key derivation
    audit.py          # Hash-chained immutable audit trail (3 journals)
    degraded.py       # Degraded mode monitor (heartbeat + preemption release)
    gdpr.py           # GDPR TTLs, right to erasure, access reports
  utils/
```

## Running
```bash
python3 run_simulation.py              # 1h demo
python3 run_simulation.py --quick      # 5min demo
python3 run_simulation.py --stress     # 20+ simultaneous missions
python3 run_protocol_test.py           # Protocol layer integration tests
python3 run_security_test.py           # Security & compliance tests (53/53)
python3 run_api.py                     # FastAPI server on :8000
# Docs at http://localhost:8000/docs
cd dashboard && npm run dev            # React dashboard on :3000
```

## Key metrics from stress test
- 32 missions completed, 67.4% avg time saved
- 144 intersections, 528 road segments
- 890x real-time speed factor
- Conflict detection and resolution working

## Protocol layer
- 4 protocols: Simulated, NTCIP 1202, OCIT-C, ETSI SPAT-EM
- Mixed-protocol networks supported (some nodes NTCIP, others OCIT, etc.)
- Factory pattern with manufacturer presets (Siemens, SWARCO, Yunex, Lacroix)
- All controllers use async interface (ready for real hardware I/O)
- Mock mode for development, production mode stubs ready for real SNMP/TCP/UDP

## Security & compliance layer
- JWT HS256 access (15min) + refresh (7 days) token pair
- Role hierarchy: api_client → operator → city_admin
- Rate limiting: 30/100/500 req/min per role (in-memory, Redis in prod)
- AES-256-GCM encryption with PBKDF2-SHA256 100k iterations
- Hash-chained audit trail: AI_DECISION / API_ACCESS / SYSTEM journals
- Degraded mode: heartbeat timeout 30s → release all preemptions → read-only
- GDPR: positions anonymised after 24h, missions purged after 90 days
- Load test: 529 intersections, corridor planning 2.3ms (< 500ms constraint)
