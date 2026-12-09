import React from 'react'
import { X, HelpCircle, Info } from 'lucide-react'
import RehearsalHoursProposal from './RehearsalHoursProposal'

export default function RehearsalRulesBar({
  rulesText,
  onChangeRulesText,
  onSubmitRules,
  chips = [],
  onRemoveChip,
  unparsedFragments = [],
  question = null,
  questionCandidates = [],
  onSelectCandidate,
  onDismissQuestion,
  loading = false,
  hoursProposal = null,
  onConfirmHoursProposal,
  onDismissHoursProposal,
  hoursSaving = false,
  hoursError = null,
}) {
  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      onSubmitRules?.()
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
        <label
          htmlFor="rehearsal-rules-text"
          style={{ fontSize: '13px', fontWeight: '500', color: 'var(--text-secondary)' }}
        >
          Tell it your rules
        </label>
        <div className="rehearsal-rules-input-row">
          <input
            id="rehearsal-rules-text"
            type="text"
            value={rulesText}
            onChange={(e) => onChangeRulesText?.(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="e.g. nothing after 10 pm, no weekends, don't move the essay, I study 8pm to 11pm"
            maxLength={1000}
            className="rehearsal-rules-input"
            aria-describedby="rehearsal-rules-hint"
          />
          <button
            id="btn-apply-rules-text"
            type="button"
            onClick={onSubmitRules}
            disabled={loading}
            className="btn-secondary"
            style={{ minHeight: '44px', minWidth: '44px', whiteSpace: 'nowrap' }}
          >
            Apply rules
          </button>
        </div>
        <span id="rehearsal-rules-hint" className="helper-text" style={{ fontSize: '12px' }}>
          Rules limit when fixes may add work. To say when you study, write it ("I study 8pm to 11pm and weekends") or edit Your study hours.
        </span>
      </div>

      {chips.length > 0 && (
        <div className="rehearsal-chip-list" role="list" aria-label="Active parsed rules">
          {chips.map((chip) => (
            <div key={chip.id} role="listitem" className="rehearsal-rule-chip">
              <span className="rehearsal-rule-chip-label">{chip.label}</span>
              <button
                type="button"
                onClick={() => onRemoveChip?.(chip)}
                aria-label={`Remove rule: ${chip.label}`}
                className="rehearsal-rule-chip-remove"
              >
                <X size={14} strokeWidth={2} aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      )}

      {unparsedFragments.length > 0 && (
        <div
          role="note"
          className="helper-text"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            padding: '8px 12px',
            borderRadius: '6px',
            background: 'var(--bg-card)',
            border: '1px solid var(--border)',
            fontSize: '12.5px',
          }}
        >
          <Info size={15} strokeWidth={1.8} aria-hidden="true" />
          <span>
            Not understood, so nothing changed for: {unparsedFragments.map((f) => `"${f}"`).join(', ')}. Try e.g. "nothing after 9pm",
            "no weekends", "don't move the essay" or "I study 8pm to 11pm".
          </span>
        </div>
      )}

      <RehearsalHoursProposal
        proposal={hoursProposal}
        onConfirm={onConfirmHoursProposal}
        onDismiss={onDismissHoursProposal}
        saving={hoursSaving}
        error={hoursError}
      />

      {question && (
        <div role="status" aria-live="polite" className="rehearsal-question-box">
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: '8px', minWidth: 0 }}>
            <HelpCircle size={17} strokeWidth={1.9} style={{ flexShrink: 0, marginTop: '2px', color: 'var(--amber-text)' }} aria-hidden="true" />
            <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: '13.5px', fontWeight: '600', color: 'var(--text-primary)', overflowWrap: 'anywhere' }}>
                {question}
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                {questionCandidates.map((cand) => (
                  <button
                    key={cand.task_id}
                    type="button"
                    onClick={() => onSelectCandidate?.(cand)}
                    className="btn-secondary"
                    style={{ minHeight: '44px', minWidth: '44px', fontSize: '13px' }}
                  >
                    Protect &ldquo;{cand.title}&rdquo;
                  </button>
                ))}
                <button
                  type="button"
                  onClick={onDismissQuestion}
                  className="btn-secondary"
                  style={{ minHeight: '44px', minWidth: '44px', fontSize: '13px' }}
                >
                  Skip
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
