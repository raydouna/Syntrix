import { useState, useCallback } from 'react'
import { useSimulation } from './hooks/useSimulation'
import CityGrid from './components/CityGrid'
import KPIPanel from './components/KPIPanel'
import MissionList from './components/MissionList'
import Header from './components/Header'

export default function App() {
  const { state, connected, missions, triggerEmergency, runDemoScenario } = useSimulation()
  const [demoBusy, setDemoBusy] = useState(false)
  const [sidebarTab, setSidebarTab] = useState('kpis') // 'kpis' | 'missions'

  const handleDemo = useCallback(async () => {
    if (demoBusy) return
    setDemoBusy(true)
    await runDemoScenario()
    setTimeout(() => setDemoBusy(false), 3000)
  }, [demoBusy, runDemoScenario])

  const handleEmergency = useCallback((opts) => {
    triggerEmergency(opts)
  }, [triggerEmergency])

  return (
    <div className="flex flex-col" style={{ height: '100svh', background: '#0a0f1e' }}>
      {/* Top bar */}
      <Header
        connected={connected}
        onDemo={handleDemo}
        onEmergency={handleEmergency}
        demoBusy={demoBusy}
      />

      {/* Main layout */}
      <div className="flex flex-1 min-h-0 gap-0">

        {/* City grid — takes most of the space */}
        <main
          className="flex-1 flex items-center justify-center p-4 min-h-0"
          style={{ background: '#0a0f1e' }}
        >
          <CityGrid state={state} />
        </main>

        {/* Right sidebar */}
        <aside
          className="flex flex-col shrink-0"
          style={{
            width: '280px',
            background: '#0d1526',
            borderLeft: '1px solid #1f2937',
          }}
        >
          {/* Sidebar tab selector */}
          <div className="flex border-b" style={{ borderColor: '#1f2937' }}>
            {['kpis', 'missions'].map(tab => (
              <button
                key={tab}
                onClick={() => setSidebarTab(tab)}
                className="flex-1 py-2.5 text-xs font-semibold uppercase tracking-wider transition-colors"
                style={{
                  color: sidebarTab === tab ? '#00D4B4' : '#4b5563',
                  borderBottom: sidebarTab === tab ? '2px solid #00D4B4' : '2px solid transparent',
                  background: 'none',
                }}
              >
                {tab === 'kpis' ? 'KPIs' : 'Missions'}
              </button>
            ))}
          </div>

          {/* Sidebar content */}
          <div className="flex-1 overflow-y-auto p-3">
            {sidebarTab === 'kpis' ? (
              <KPIPanel kpis={state.kpis} />
            ) : (
              <div className="flex flex-col gap-2">
                <div className="text-xs font-semibold uppercase tracking-widest text-gray-600 px-1 mb-1">
                  Recent Missions
                </div>
                <MissionList missions={missions} />
              </div>
            )}
          </div>

          {/* Bottom — active corridors quick view */}
          {state.corridors.length > 0 && (
            <div
              className="p-3 border-t"
              style={{ borderColor: '#1f2937' }}
            >
              <div className="text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">
                Active Corridors
              </div>
              <div className="flex flex-col gap-1.5">
                {state.corridors.map(c => (
                  <div
                    key={c.mission_id}
                    className="flex items-center justify-between rounded-lg px-3 py-2 text-xs"
                    style={{ background: '#111827', border: '1px solid #00D4B420' }}
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className="w-1.5 h-1.5 rounded-full pulse-teal"
                        style={{ background: '#00D4B4' }}
                      />
                      <span className="font-mono text-gray-300">{c.mission_id}</span>
                      <span
                        className="px-1.5 rounded text-xs font-bold"
                        style={{
                          background: c.priority === 1 ? '#ef444420' : '#3b82f620',
                          color:      c.priority === 1 ? '#f87171'  : '#60a5fa',
                        }}
                      >
                        P{c.priority}
                      </span>
                    </div>
                    <span style={{ color: '#00D4B4' }} className="font-semibold">
                      {c.eta_s?.toFixed(0)}s
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </aside>
      </div>

      {/* Bottom status bar */}
      <div
        className="flex items-center justify-between px-6 py-1.5 text-xs shrink-0"
        style={{
          background: '#0d1526',
          borderTop: '1px solid #1f2937',
          color: '#4b5563',
        }}
      >
        <span>
          144 intersections · 528 segments · 8 ambulances
        </span>
        <span>
          {state.vehicles.filter(v => v.status !== 'idle').length} units active
          {' · '}
          {state.lights_preempted.length} lights preempted
          {' · '}
          {state.kpis.civilian_vehicles} civilians
        </span>
      </div>
    </div>
  )
}
