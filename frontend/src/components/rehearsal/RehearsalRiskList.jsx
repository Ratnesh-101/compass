import React from 'react'

const RISK_STYLES = {
  high: { bg: 'var(--danger-bg)', text: 'var(--danger-text)', prefix: '!' },
  medium: { bg: 'var(--bg-card-soft)', text: 'var(--amber-text)', prefix: '~' },
  low: { bg: 'var(--bg-card-soft)', text: 'var(--text-secondary)', prefix: '·' },
  clear: { bg: 'var(--bg-card-soft)', text: 'var(--guide-green-text)', prefix: '✓' },
  later: { bg: 'var(--bg-card-soft)', text: 'var(--text-secondary)', prefix: '→' },
}

export default function RehearsalRiskList({ riskList }) {
  return (
    <section
      aria-label="Per-task miss risk"
      style={{
        background: 'var(--bg-card)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius-card)',
        padding: '18px 20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '12px',
        minWidth: 0,
      }}
    >
      <h2 style={{ fontSize: '15px', fontWeight: '600', margin: 0 }}>Task Risk Breakdown</h2>
      <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: '8px', margin: 0, padding: 0 }}>
        {riskList.map((task) => {
          const rs = RISK_STYLES[task.riskLevel] || RISK_STYLES.clear
          return (
            <li
              key={task.taskId}
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: '10px',
                padding: '10px 12px',
                borderRadius: '6px',
                background: 'var(--bg-card-soft)',
                border: '1px solid var(--border)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                <span className={`domain-swatch swatch-${task.domain || 'general'}`} aria-hidden="true" />
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: '13.5px', fontWeight: '600', color: 'var(--text-primary)', overflowWrap: 'anywhere' }}>
                    {task.title}
                  </div>
                  <div className="helper-text" style={{ fontSize: '12px' }}>
                    Due: {task.dueLabel} · Est. {task.durationMinutes}m
                  </div>
                </div>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <span
                  style={{
                    fontSize: '12px',
                    fontWeight: '600',
                    padding: '3px 8px',
                    borderRadius: 'var(--radius-chip)',
                    background: rs.bg,
                    color: rs.text,
                    border: '1px solid var(--border)',
                  }}
                >
                  {rs.prefix} {task.riskLabel}
                </span>
                <span className="mono" style={{ fontSize: '13px', fontWeight: '600', color: 'var(--text-primary)', minWidth: '42px', textAlign: 'right' }}>
                  {task.notDueThisWeek ? `${task.fitPctText} fits` : `${task.missPctText} miss`}
                </span>
              </div>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
