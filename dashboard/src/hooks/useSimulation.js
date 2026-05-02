/**
 * WebSocket hook — connects to /ws/realtime and maintains live simulation state.
 * Also exposes triggerEmergency() to POST /api/emergency.
 */

import { useState, useEffect, useRef, useCallback } from 'react'

// En prod (HTTPS via Railway/nginx) → wss:// et même origine
// En dev (Vite proxy sur :3000)     → ws://localhost:3000
const _proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
const WS_URL  = `${_proto}//${window.location.host}/ws/realtime`
const API_URL = window.location.origin

const EMPTY_STATE = {
  ts: 0,
  vehicles: [],
  corridors: [],
  kpis: {
    missions_completed: 0,
    missions_active: 0,
    avg_time_saved_pct: 0,
    avg_response_time_s: 0,
    total_preemptions: 0,
    total_red_lights_avoided: 0,
    civilian_vehicles: 0,
    sim_time_s: 0,
    sim_speed_factor: 0,
  },
  lights_preempted: [],
}

export function useSimulation() {
  const [state, setState] = useState(EMPTY_STATE)
  const [connected, setConnected] = useState(false)
  const [missions, setMissions] = useState([])
  const wsRef = useRef(null)
  const reconnectRef = useRef(null)

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return

    const ws = new WebSocket(WS_URL)
    wsRef.current = ws

    ws.onopen = () => {
      setConnected(true)
      if (reconnectRef.current) {
        clearTimeout(reconnectRef.current)
        reconnectRef.current = null
      }
    }

    ws.onmessage = (e) => {
      try {
        const data = JSON.parse(e.data)
        setState(data)
      } catch {}
    }

    ws.onclose = () => {
      setConnected(false)
      reconnectRef.current = setTimeout(connect, 2000)
    }

    ws.onerror = () => ws.close()
  }, [])

  useEffect(() => {
    connect()
    return () => {
      if (reconnectRef.current) clearTimeout(reconnectRef.current)
      wsRef.current?.close()
    }
  }, [connect])

  // Fetch mission history every 3s
  useEffect(() => {
    const fetchMissions = async () => {
      try {
        const res = await fetch(`${API_URL}/api/missions?limit=10`)
        if (res.ok) setMissions(await res.json())
      } catch {}
    }
    fetchMissions()
    const interval = setInterval(fetchMissions, 3000)
    return () => clearInterval(interval)
  }, [])

  const triggerEmergency = useCallback(async (opts = {}) => {
    const body = {
      priority: opts.priority ?? 1,
      ...(opts.origin_row != null ? { origin_row: opts.origin_row, origin_col: opts.origin_col } : {}),
      ...(opts.dest_row != null   ? { destination_row: opts.dest_row, destination_col: opts.dest_col } : {}),
    }
    try {
      const res = await fetch(`${API_URL}/api/emergency`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      return res.ok ? await res.json() : null
    } catch {
      return null
    }
  }, [])

  const runDemoScenario = useCallback(async () => {
    // 3 missions in quick succession: P1 + two P2
    const scenarios = [
      { priority: 1, origin_row: 8, origin_col: 4 },
      { priority: 2, origin_row: 2, origin_col: 9 },
      { priority: 2, origin_row: 5, origin_col: 2 },
    ]
    for (const s of scenarios) {
      await triggerEmergency(s)
      await new Promise(r => setTimeout(r, 600))
    }
  }, [triggerEmergency])

  return { state, connected, missions, triggerEmergency, runDemoScenario }
}
