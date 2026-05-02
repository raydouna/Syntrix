/**
 * KPIPanel — live performance metrics with animated counters.
 * Shows the 6 key investor metrics in a dark card grid.
 */

import { useRef, useEffect } from 'react'

function KPICard({ label, value, unit, color, large, glow }) {
  const prevRef = useRef(value)
  const changed = prevRef.current !== value
  useEffect(() => { prevRef.current = value })

  return (
    <div
      className="rounded-xl p-4 flex flex-col gap-1"
      style={{
        background: '#111827',
        border: `1px solid ${glow ? color : '#1f2937'}`,
        boxShadow: glow ? `0 0 12px ${color}33` : 'none',
        transition: 'border-color 0.3s, box-shadow 0.3s',
      }}
    >
      <span className="text-xs font-medium uppercase tracking-wider text-gray-500">
        {label}
      </span>
      <div className="flex items-end gap-1">
        <span
          key={value}   // re-mount on change → triggers CSS animation
          className="font-bold tabular-nums fade-up"
          style={{
            fontSize: large ? '2rem' : '1.5rem',
            lineHeight: 1,
            color: color,
          }}
        >
          {value}
        </span>
        {unit && (
          <span className="text-sm text-gray-500 mb-1">{unit}</span>
        )}
      </div>
    </div>
  )
}

function SimClock({ simTimeS, speedFactor }) {
  const h = Math.floor(simTimeS / 3600)
  const m = Math.floor((simTimeS % 3600) / 60)
  const s = Math.floor(simTimeS % 60)
  const timeStr = `${String(h).padStart(2,'0')}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`

  return (
    <div className="rounded-xl p-4 flex flex-col gap-1"
      style={{ background: '#111827', border: '1px solid #1f2937' }}>
      <span className="text-xs font-medium uppercase tracking-wider text-gray-500">
        Simulation Time
      </span>
      <span className="font-mono font-bold text-2xl" style={{ color: '#00D4B4' }}>
        {timeStr}
      </span>
      <span className="text-xs text-gray-600 mt-1">
        {speedFactor}× real-time
      </span>
    </div>
  )
}

export default function KPIPanel({ kpis }) {
  const {
    missions_completed = 0,
    missions_active = 0,
    avg_time_saved_pct = 0,
    avg_response_time_s = 0,
    total_preemptions = 0,
    total_red_lights_avoided = 0,
    civilian_vehicles = 0,
    sim_time_s = 0,
    sim_speed_factor = 0,
  } = kpis

  return (
    <div className="flex flex-col gap-3">

      <div className="text-xs font-semibold uppercase tracking-widest text-gray-600 px-1">
        Live Performance
      </div>

      {/* Big hero metric */}
      <div className="rounded-xl p-5 text-center"
        style={{
          background: 'linear-gradient(135deg, #0d2a24 0%, #0a1a2e 100%)',
          border: '1px solid #00D4B420',
        }}>
        <div className="text-xs uppercase tracking-widest text-gray-500 mb-2">Avg Time Saved</div>
        <div className="font-black tabular-nums fade-up"
          style={{ fontSize: '3.5rem', lineHeight: 1, color: '#00D4B4' }}
          key={avg_time_saved_pct}>
          {avg_time_saved_pct.toFixed(1)}
          <span className="text-2xl font-bold">%</span>
        </div>
        <div className="text-xs text-gray-500 mt-2">vs without RescueSync</div>
      </div>

      {/* Grid of KPIs */}
      <div className="grid grid-cols-2 gap-2">
        <KPICard
          label="Completed"
          value={missions_completed}
          color="#00D4B4"
          glow={missions_completed > 0}
        />
        <KPICard
          label="Active Now"
          value={missions_active}
          color="#F59E0B"
          glow={missions_active > 0}
        />
        <KPICard
          label="Preemptions"
          value={total_preemptions}
          color="#a78bfa"
        />
        <KPICard
          label="Red Lights Avoided"
          value={total_red_lights_avoided}
          color="#34d399"
        />
        <KPICard
          label="Avg Response"
          value={avg_response_time_s.toFixed(0)}
          unit="s"
          color="#60a5fa"
        />
        <KPICard
          label="Civilians"
          value={civilian_vehicles}
          color="#6b7280"
        />
      </div>

      <SimClock simTimeS={sim_time_s} speedFactor={sim_speed_factor} />
    </div>
  )
}
