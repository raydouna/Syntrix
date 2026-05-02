/**
 * CityGrid — 12x12 interactive urban map.
 *
 * Renders:
 * - Road segments (arterials wider/lighter than local streets)
 * - Traffic lights at every intersection (green/amber/red, glow when preempted)
 * - Green corridor highlighted in teal
 * - Ambulance icons positioned on the grid
 */

import { useMemo } from 'react'

const GRID = 12
const CELL = 52        // px per cell
const DOT  = 14        // offset from SVG edge — must be >= icon half-width (10)
const ROAD_W = { arterial: 5, collector: 3, local: 2 }
const ARTERIALS = new Set([0, 3, 6, 9, 11])
const COLLECTORS = new Set([1, 4, 7, 10])

function roadType(idx) {
  if (ARTERIALS.has(idx))  return 'arterial'
  if (COLLECTORS.has(idx)) return 'collector'
  return 'local'
}

function segmentColor(rFrom, cFrom, rTo, cTo, corridorEdges) {
  const key = `${rFrom},${cFrom}-${rTo},${cTo}`
  if (corridorEdges.has(key)) return '#00D4B4'
  return '#1e2a3a'
}

function buildCorridorEdgeSet(corridors) {
  const s = new Set()
  for (const c of corridors) {
    for (let i = 0; i < c.path.length - 1; i++) {
      const a = c.path[i], b = c.path[i + 1]
      s.add(`${a.row},${a.col}-${b.row},${b.col}`)
      s.add(`${b.row},${b.col}-${a.row},${a.col}`) // bidirectional highlight
    }
  }
  return s
}

function phaseColor(phase, preempted) {
  if (preempted) return '#00D4B4'
  if (phase === 'green')  return '#22c55e'
  if (phase === 'amber')  return '#F59E0B'
  return '#ef4444'
}

function lightGlow(phase, preempted) {
  if (preempted) return 'drop-shadow(0 0 4px #00D4B4)'
  if (phase === 'green')  return 'drop-shadow(0 0 3px #22c55e)'
  if (phase === 'amber')  return 'drop-shadow(0 0 3px #F59E0B)'
  return 'none'
}

// Ambulance SVG icon — centered on (cx, cy)
function AmbulanceIcon({ cx, cy, status }) {
  const active = status === 'en_route' || status === 'dispatched'
  // icon is 20×14, centered
  const x = cx - 10
  const y = cy - 7
  return (
    <g>
      {/* Ping ring when active */}
      {active && (
        <circle cx={cx} cy={cy} r="10" fill="none" stroke="#00D4B4" strokeWidth="1.5">
          <animate attributeName="r" values="10;18;10" dur="1.4s" repeatCount="indefinite" />
          <animate attributeName="opacity" values="0.7;0;0.7" dur="1.4s" repeatCount="indefinite" />
        </circle>
      )}
      {/* Vehicle body */}
      <rect x={x} y={y} width="20" height="14" rx="2"
        fill={active ? '#004d42' : '#1e3040'}
        stroke={active ? '#00D4B4' : '#475569'}
        strokeWidth={active ? 1.5 : 1} />
      {/* Medical cross */}
      <rect x={cx - 2} y={y + 2} width="4" height="10" rx="1"
        fill={active ? '#00D4B4' : '#94a3b8'} />
      <rect x={x + 2} y={cy - 2} width="16" height="4" rx="1"
        fill={active ? '#00D4B4' : '#94a3b8'} />
      {/* Siren */}
      {active && (
        <circle cx={cx} cy={y - 2} r="2.5" fill="#F59E0B">
          <animate attributeName="opacity" values="1;0.1;1" dur="0.5s" repeatCount="indefinite" />
        </circle>
      )}
    </g>
  )
}

export default function CityGrid({ state }) {
  const { vehicles = [], corridors = [], lights_preempted = [], network_lights = {} } = state

  const preemptedSet = useMemo(() =>
    new Set(lights_preempted.map(p => `${p.row},${p.col}`)),
    [lights_preempted]
  )

  const corridorEdges = useMemo(() =>
    buildCorridorEdgeSet(corridors),
    [corridors]
  )

  const W = (GRID - 1) * CELL + DOT * 2
  const H = W

  return (
    <div className="relative flex-1 flex items-center justify-center">
      {/* Grid label */}
      <div className="absolute top-2 left-3 text-xs text-gray-500 font-mono">
        12×12 · 144 intersections
      </div>

      <svg
        width={W} height={H}
        viewBox={`0 0 ${W} ${H}`}
        style={{ maxWidth: '100%', maxHeight: '100%' }}
      >
        {/* Grid background */}
        <rect x="0" y="0" width={W} height={H} fill="#0a0f1e" rx="8" />
        {/* Road segments — horizontal */}
        {Array.from({ length: GRID }, (_, r) =>
          Array.from({ length: GRID - 1 }, (_, c) => {
            const x1 = c * CELL + DOT
            const x2 = (c + 1) * CELL + DOT
            const y  = r * CELL + DOT
            const rt = roadType(r)
            const color = segmentColor(r, c, r, c + 1, corridorEdges)
            const onCorridor = corridorEdges.has(`${r},${c}-${r},${c+1}`)
            return (
              <line key={`h-${r}-${c}`}
                x1={x1} y1={y} x2={x2} y2={y}
                stroke={color}
                strokeWidth={ROAD_W[rt] + (onCorridor ? 2 : 0)}
                strokeLinecap="round"
                style={onCorridor ? { filter: 'drop-shadow(0 0 3px #00D4B4)' } : {}}
              />
            )
          })
        )}

        {/* Road segments — vertical */}
        {Array.from({ length: GRID }, (_, r) =>
          Array.from({ length: GRID - 1 }, (_, c) => {
            const y1 = r * CELL + DOT
            const y2 = (r + 1) * CELL + DOT
            const x  = c * CELL + DOT
            const rt = roadType(c)
            const color = segmentColor(r, c, r + 1, c, corridorEdges)
            const onCorridor = corridorEdges.has(`${r},${c}-${r+1},${c}`)
            return (
              <line key={`v-${r}-${c}`}
                x1={x} y1={y1} x2={x} y2={y2}
                stroke={color}
                strokeWidth={ROAD_W[rt] + (onCorridor ? 2 : 0)}
                strokeLinecap="round"
                style={onCorridor ? { filter: 'drop-shadow(0 0 3px #00D4B4)' } : {}}
              />
            )
          })
        )}

        {/* Traffic lights at each intersection */}
        {Array.from({ length: GRID }, (_, r) =>
          Array.from({ length: GRID }, (_, c) => {
            const key = `${r},${c}`
            const preempted = preemptedSet.has(key)

            // Determine phase from state — fallback to red
            const lightData = network_lights[key]
            const phase = lightData?.phase ?? (preempted ? 'green' : 'red')

            const cx = c * CELL + DOT
            const cy = r * CELL + DOT
            const r2 = ARTERIALS.has(r) && ARTERIALS.has(c) ? 5 : 4

            return (
              <circle key={key}
                cx={cx} cy={cy} r={r2}
                fill={phaseColor(phase, preempted)}
                style={{ filter: lightGlow(phase, preempted) }}
              />
            )
          })
        )}

        {/* Emergency vehicles */}
        {vehicles.map(v => {
          const cx = v.position.col * CELL + DOT
          const cy = v.position.row * CELL + DOT
          return (
            <AmbulanceIcon key={v.vehicle_id} cx={cx} cy={cy} status={v.status} />
          )
        })}

        {/* Corridor origin/destination markers */}
        {corridors.map(c => (
          <g key={`markers-${c.mission_id}`}>
            {/* Origin — pulsing red circle */}
            <circle
              cx={c.origin.col * CELL + DOT}
              cy={c.origin.row * CELL + DOT}
              r={8} fill="none" stroke="#ef4444" strokeWidth="2"
            >
              <animate attributeName="r" values="7;12;7" dur="1.2s" repeatCount="indefinite" />
              <animate attributeName="opacity" values="1;0.3;1" dur="1.2s" repeatCount="indefinite" />
            </circle>
            {/* Destination — hospital cross */}
            <rect
              x={c.destination.col * CELL + DOT - 6}
              y={c.destination.row * CELL + DOT - 6}
              width={12} height={12} rx={2}
              fill="#1e3a5f" stroke="#3b82f6" strokeWidth="1.5"
            />
            <text
              x={c.destination.col * CELL + DOT}
              y={c.destination.row * CELL + DOT + 4}
              textAnchor="middle" fontSize="8" fill="#93c5fd" fontWeight="bold"
            >H</text>
          </g>
        ))}
      </svg>
    </div>
  )
}
