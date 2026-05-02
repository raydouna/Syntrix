export default function Header({ connected, onDemo, onEmergency, demoBusy }) {
  return (
    <header
      className="flex items-center justify-between px-6 py-3 shrink-0"
      style={{
        background: '#0d1526',
        borderBottom: '1px solid #1f2937',
        backdropFilter: 'blur(8px)',
      }}
    >
      {/* Logo */}
      <div className="flex items-center gap-3">
        <div className="relative w-8 h-8">
          <div className="w-8 h-8 rounded-lg flex items-center justify-center"
            style={{ background: 'linear-gradient(135deg, #00D4B4, #0088aa)' }}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
              <path d="M12 2L2 7v10l10 5 10-5V7L12 2z" stroke="white" strokeWidth="2"
                strokeLinejoin="round" fill="none" />
              <path d="M12 8v8M8 12h8" stroke="white" strokeWidth="2.5"
                strokeLinecap="round" />
            </svg>
          </div>
        </div>
        <div>
          <span className="font-bold text-white tracking-tight">RescueSync</span>
          <span className="text-xs text-gray-500 ml-2 hidden sm:inline">
            Emergency Corridor AI
          </span>
        </div>
      </div>

      {/* Center — connection status */}
      <div className="flex items-center gap-2 text-xs">
        <span
          className="w-2 h-2 rounded-full"
          style={{
            background: connected ? '#22c55e' : '#ef4444',
            boxShadow: connected ? '0 0 6px #22c55e' : 'none',
          }}
        />
        <span className="text-gray-500">
          {connected ? 'Live' : 'Connecting…'}
        </span>
      </div>

      {/* Actions */}
      <div className="flex items-center gap-2">
        {/* P1 emergency */}
        <button
          onClick={() => onEmergency({ priority: 1 })}
          className="px-3 py-1.5 rounded-lg text-xs font-semibold transition-all active:scale-95"
          style={{
            background: '#ef444415',
            border: '1px solid #ef444440',
            color: '#f87171',
          }}
        >
          P1 Critical
        </button>

        {/* P2 emergency */}
        <button
          onClick={() => onEmergency({ priority: 2 })}
          className="px-3 py-1.5 rounded-lg text-xs font-semibold transition-all active:scale-95"
          style={{
            background: '#3b82f615',
            border: '1px solid #3b82f640',
            color: '#60a5fa',
          }}
        >
          P2 Standard
        </button>

        {/* Demo button */}
        <button
          onClick={onDemo}
          disabled={demoBusy || !connected}
          className="px-4 py-1.5 rounded-lg text-xs font-bold transition-all active:scale-95 disabled:opacity-40"
          style={{
            background: demoBusy
              ? '#00D4B420'
              : 'linear-gradient(135deg, #00D4B4, #0099aa)',
            color: 'white',
            boxShadow: demoBusy ? 'none' : '0 0 12px #00D4B440',
          }}
        >
          {demoBusy ? (
            <span className="flex items-center gap-1.5">
              <span className="w-3 h-3 rounded-full border-2 border-white/30 border-t-white spin inline-block" />
              Running…
            </span>
          ) : '▶ Demo'}
        </button>
      </div>
    </header>
  )
}
