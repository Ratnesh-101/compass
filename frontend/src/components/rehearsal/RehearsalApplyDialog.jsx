import React from 'react'
import { AlertTriangle, Check, CalendarClock } from 'lucide-react'
import Dialog from '../Dialog'
import { formatConfirmChangeLines, optionTouchesPreferences } from '../../utils/rehearsalDirector'

export default function RehearsalApplyDialog({
  option,
  applying = false,
  error = null,
  onCancel,
  onConfirm,
}) {
  if (!option) return null
  const lines = formatConfirmChangeLines(option)
  const touchesPreferences = optionTouchesPreferences(option)

  return (
    <div
      className="rehearsal-apply-dialog-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget && !applying) {
          onCancel?.()
        }
      }}
    >
      <Dialog
        onClose={onCancel}
        closeOnEscape={!applying}
        className="rehearsal-apply-dialog"
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          <div>
            <h2 style={{ fontSize: '18px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
              Confirm schedule changes
            </h2>
            <p className="helper-text" style={{ marginTop: '4px', marginBottom: 0 }}>
              Review exactly what will change before saving. You can undo right after if nothing else modifies these items.
            </p>
          </div>

          <ul
            aria-label="Exact changes to apply"
            style={{
              margin: 0,
              padding: '12px 14px 12px 28px',
              background: 'var(--bg-card-soft)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-card)',
              display: 'flex',
              flexDirection: 'column',
              gap: '8px',
            }}
          >
            {lines.map((line) => (
              <li key={line.key} style={{ fontSize: '13.5px', color: 'var(--text-primary)', lineHeight: 1.4, overflowWrap: 'anywhere' }}>
                <div style={{ fontWeight: '600' }}>{line.title}</div>
                {line.detail && (
                  <div className="helper-text" style={{ fontSize: '12.5px' }}>
                    {line.detail}
                  </div>
                )}
              </li>
            ))}
          </ul>

          {touchesPreferences && (
            <div
              role="note"
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: '8px',
                padding: '10px 12px',
                borderRadius: 'var(--radius-btn)',
                background: 'var(--bg-card-soft)',
                border: '1px solid var(--amber-text)',
                color: 'var(--text-primary)',
                fontSize: '13px',
                lineHeight: 1.4,
              }}
            >
              <CalendarClock size={17} strokeWidth={1.8} style={{ flexShrink: 0, marginTop: '1px', color: 'var(--amber-text)' }} aria-hidden="true" />
              <span>
                <strong>Saved preferences note:</strong> Evening and weekend edits update your saved scheduling preferences, which affects future weeks too.
              </span>
            </div>
          )}

          {error && (
            <div
              role="alert"
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                padding: '10px 12px',
                borderRadius: 'var(--radius-btn)',
                background: 'var(--danger-bg)',
                color: 'var(--danger-text)',
                fontSize: '13px',
                fontWeight: '500',
              }}
            >
              <AlertTriangle size={16} strokeWidth={1.8} aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'flex-end', flexWrap: 'wrap', gap: '10px', marginTop: '4px' }}>
            <button
              type="button"
              onClick={onCancel}
              disabled={applying}
              className="btn-secondary"
              style={{ minHeight: '44px', minWidth: '44px' }}
            >
              Cancel
            </button>
            <button
              id="btn-confirm-rehearsal-apply"
              type="button"
              data-autofocus
              onClick={onConfirm}
              disabled={applying}
              aria-busy={applying}
              className="btn-primary-amber"
              style={{ minHeight: '44px', minWidth: '44px', opacity: applying ? 0.75 : 1 }}
            >
              <Check size={16} strokeWidth={2} aria-hidden="true" />
              <span>{applying ? 'Applying…' : 'Confirm and apply'}</span>
            </button>
          </div>
        </div>
      </Dialog>
    </div>
  )
}
