import React from 'react'
import { Clock } from 'lucide-react'

// "I study 8pm to 11pm and weekends" is offered as a study-hours change; nothing changes until confirmed.
export default function RehearsalHoursProposal({ proposal, onConfirm, onDismiss, saving = false, error = null }) {
  if (!proposal) return null
  return (
    <div role="status" aria-live="polite" className="rehearsal-question-box" data-testid="rehearsal-hours-proposal">
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '8px' }}>
        <Clock size={16} strokeWidth={1.8} aria-hidden="true" style={{ flexShrink: 0, marginTop: '2px' }} />
        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', minWidth: 0 }}>
          <span style={{ fontWeight: 600 }}>Change your study hours to: {proposal.label}?</span>
          {proposal.note && <span>{proposal.note}</span>}
          <span className="helper-text" style={{ fontSize: '12px' }}>
            This changes your study hours for the whole app, then re-runs the rehearsal. Nothing has changed yet.
          </span>
        </div>
      </div>
      {error && (
        <div role="alert" style={{ color: 'var(--danger-text)', fontSize: '12.5px', fontWeight: 500 }}>
          {error}
        </div>
      )}
      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
        <button
          type="button"
          className="btn-primary-amber"
          onClick={onConfirm}
          disabled={saving}
          aria-busy={saving}
          style={{ minHeight: '44px', minWidth: '44px' }}
        >
          {saving ? 'Saving…' : 'Use these hours'}
        </button>
        <button type="button" className="btn-secondary" onClick={onDismiss} disabled={saving} style={{ minHeight: '44px', minWidth: '44px' }}>
          No thanks
        </button>
      </div>
    </div>
  )
}
