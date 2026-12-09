import React from 'react'
import { AlertTriangle, CheckCircle2 } from 'lucide-react'

export default function RehearsalSummaryCards({ data, odds, breakSummary }) {
  return (
    <div className="rehearsal-summary-grid">
      <section
        aria-label="Deadline odds summary"
        style={{
          background: 'var(--bg-card)',
          border: '1px solid var(--border)',
          borderRadius: 'var(--radius-card)',
          padding: '18px 20px',
          display: 'flex',
          flexDirection: 'column',
          gap: '8px',
          minWidth: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
          <h2 className="helper-text" style={{ margin: 0, fontWeight: '600', textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '12px' }}>
            All deadlines met
          </h2>
          <span
            data-testid="rehearsal-calibration-label"
            style={{
              fontSize: '12px',
              fontWeight: '600',
              padding: '2px 8px',
              borderRadius: 'var(--radius-chip)',
              background: 'var(--bg-card-soft)',
              border: '1px solid var(--border)',
              color: data.calibration?.source === 'history' ? 'var(--guide-green-text)' : 'var(--amber-text)',
            }}
          >
            {odds.label}
          </span>
        </div>
        <div className="mono" style={{ fontSize: '28px', fontWeight: '600', color: 'var(--text-primary)' }}>
          {odds.text}
        </div>
        <p className="helper-text">
          90% Wilson interval across {data.runs} runs ({data.considered_tasks} task{data.considered_tasks === 1 ? '' : 's'}, {data.timezone}).
        </p>
      </section>

      <section
        aria-label="Most likely break day"
        style={{
          background: breakSummary.hasBreak ? 'var(--danger-bg)' : 'var(--bg-card)',
          border: breakSummary.hasBreak ? '2px solid var(--danger-text)' : '1px solid var(--border)',
          borderRadius: 'var(--radius-card)',
          padding: '18px 20px',
          display: 'flex',
          flexDirection: 'column',
          gap: '8px',
          minWidth: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
          <h2
            className="helper-text"
            style={{
              margin: 0,
              fontWeight: '600',
              textTransform: 'uppercase',
              letterSpacing: '0.04em',
              fontSize: '12px',
              color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--text-muted)',
            }}
          >
            Break day outlook
          </h2>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '5px',
              fontSize: '12px',
              fontWeight: '600',
              padding: '2px 8px',
              borderRadius: 'var(--radius-chip)',
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--guide-green-text)',
            }}
          >
            {breakSummary.hasBreak ? (
              <AlertTriangle size={13} strokeWidth={1.8} aria-hidden="true" />
            ) : (
              <CheckCircle2 size={13} strokeWidth={1.8} aria-hidden="true" />
            )}
            <span>{breakSummary.badgeText}</span>
          </span>
        </div>
        <div style={{ fontSize: '22px', fontWeight: '600', color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--text-primary)' }}>
          {breakSummary.dayLabel}
        </div>
        <p className="helper-text" style={{ color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--text-muted)' }}>
          {breakSummary.hasBreak
            ? `${breakSummary.probText} of simulated weeks hit their first missed deadline here.`
            : 'No simulated run hit a deadline miss in the next 7 days.'}
        </p>
      </section>
    </div>
  )
}
