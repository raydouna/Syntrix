/**
 * MissionList — scrollable history of recent missions.
 * Shows status, priority, time saved, and preemptions.
 */

function PriorityBadge({ p }) {
  return (
    <span
      className="text-xs font-bold px-2 py-0.5 rounded-full"
      style={{
        background: p === 1 ? '#ef444420' : '#3b82f620',
        color:      p === 1 ? '#f87171'  : '#60a5fa',
        border:    `1px solid ${p === 1 ? '#ef444440' : '#3b82f640'}`,
      }}
    >
      P{p}
    </span>
  )
}

function StatusDot({ status }) {
  const colors = {
    active:    '#F59E0B',
    completed: '#22c55e',
    pending:   '#6b7280',
    cancelled: '#ef4444',
  }
  return (
    <span
      className="inline-block w-2 h-2 rounded-full"
      style={{ background: colors[status] ?? '#6b7280' }}
    />
  )
}

export default function MissionList({ missions }) {
  if (!missions.length) {
    return (
      <div className="text-center text-gray-600 text-sm py-8">
        No missions yet. Trigger an emergency to start.
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-2">
      {missions.map((m) => (
        <div
          key={m.mission_id}
          className="rounded-lg p-3 slide-in"
          style={{ background: '#111827', border: '1px solid #1f2937' }}
        >
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-2">
              <StatusDot status={m.status} />
              <span className="text-sm font-mono text-gray-300">{m.mission_id}</span>
            </div>
            <PriorityBadge p={m.priority} />
          </div>

          <div className="flex items-center justify-between text-xs text-gray-500">
            <span>
              ({m.origin.row},{m.origin.col}) → ({m.destination.row},{m.destination.col})
            </span>
            {m.time_saved_pct != null && (
              <span style={{ color: '#00D4B4' }} className="font-semibold">
                −{m.time_saved_pct}%
              </span>
            )}
          </div>

          {m.actual_time_s != null && (
            <div className="mt-2 flex gap-3 text-xs">
              <span className="text-gray-600">
                {m.actual_time_s.toFixed(0)}s
                <span className="text-gray-700 ml-1">
                  vs {m.baseline_time_s?.toFixed(0)}s
                </span>
              </span>
              <span className="text-purple-400">
                {m.preemptions} preemptions
              </span>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
