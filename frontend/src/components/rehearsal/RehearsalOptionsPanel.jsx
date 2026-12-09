import React, { useMemo } from 'react'
import { Sparkles, Lock, Unlock, AlertTriangle, RefreshCw, Info, ArrowRight, Check } from 'lucide-react'
import { SkeletonRegion, SkeletonBlock, SkeletonText } from '../Skeleton'
import { formatOptionCards, getOptionsPanelState } from '../../utils/rehearsal'
import RehearsalRulesBar from './RehearsalRulesBar'

export default function RehearsalOptionsPanel({
  data,
  constraints,
  onChangeConstraints,
  onFindFixes,
  optionsData,
  loading,
  error,
  stale,
  rulesText = '',
  onChangeRulesText,
  chips = [],
  onRemoveChip,
  unparsedFragments = [],
  question = null,
  questionCandidates = [],
  onSelectQuestionCandidate,
  onDismissQuestion,
  onRequestApply,
  hoursProposalProps = {},
}) {
  const panelState = useMemo(
    () => getOptionsPanelState({ loading, error, optionsData }),
    [loading, error, optionsData]
  )
  const cards = useMemo(() => formatOptionCards(optionsData, data), [optionsData, data])
  const movableTasks = useMemo(
    () => (Array.isArray(data?.per_task_miss_probability) ? data.per_task_miss_probability.filter((t) => t.task_id != null) : []),
    [data]
  )
  const protectedSet = useMemo(() => new Set(constraints.protectedTaskIds || []), [constraints.protectedTaskIds])
  const relaxations = Array.isArray(optionsData?.relaxation_suggestions) ? optionsData.relaxation_suggestions : []

  const toggleProtectedTask = (taskId) => {
    const next = new Set(constraints.protectedTaskIds || [])
    if (next.has(taskId)) {
      next.delete(taskId)
    } else {
      next.add(taskId)
    }
    onChangeConstraints({ ...constraints, protectedTaskIds: Array.from(next) })
  }

  const announcement = useMemo(() => {
    if (loading) return 'Searching for schedule fixes.'
    if (error) return `Fix search failed: ${error}`
    if (panelState === 'ready') return `Found ${cards.length} fix option${cards.length === 1 ? '' : 's'}.`
    if (panelState === 'empty') return 'No change within your rules helps.'
    return ''
  }, [loading, error, panelState, cards.length])

  return (
    <section
      aria-label="Fix options and schedule constraints"
      style={{
        background: 'var(--bg-card)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius-card)',
        padding: '18px 20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '16px',
        minWidth: 0,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
        <div style={{ minWidth: 0 }}>
          <h2 style={{ fontSize: '16px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
            Explore Fixes
          </h2>
          <p className="helper-text" style={{ marginTop: '3px' }}>
            Search for the fewest edits that raise your odds within your rules. Nothing is applied yet.
          </p>
        </div>

        <button
          id="btn-find-fixes"
          type="button"
          onClick={onFindFixes}
          disabled={loading}
          aria-busy={loading}
          className="btn-primary-amber"
          style={{ minHeight: '44px', minWidth: '44px', opacity: loading ? 0.75 : 1 }}
        >
          {loading ? (
            <RefreshCw size={16} strokeWidth={1.8} className="animate-spin" aria-hidden="true" />
          ) : (
            <Sparkles size={16} strokeWidth={1.8} aria-hidden="true" />
          )}
          <span>{loading ? 'Finding fixes…' : 'Find fixes'}</span>
        </button>
      </div>

      <fieldset className="rehearsal-constraints-fieldset">
        <legend style={{ fontSize: '13px', fontWeight: '600', color: 'var(--text-primary)', padding: '0 6px' }}>
          Your rules
        </legend>

        <RehearsalRulesBar
          rulesText={rulesText}
          onChangeRulesText={onChangeRulesText}
          onSubmitRules={onFindFixes}
          chips={chips}
          onRemoveChip={onRemoveChip}
          unparsedFragments={unparsedFragments}
          question={question}
          questionCandidates={questionCandidates}
          onSelectCandidate={onSelectQuestionCandidate}
          onDismissQuestion={onDismissQuestion}
          loading={loading}
          {...hoursProposalProps}
        />

        <div className="rehearsal-constraints-grid">
          <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
            <label htmlFor="rehearsal-latest-end" style={{ fontSize: '13px', fontWeight: '500', color: 'var(--text-secondary)' }}>
              Latest finish time
            </label>
            <input
              id="rehearsal-latest-end"
              type="time"
              value={constraints.latestEndTime}
              onChange={(e) => onChangeConstraints({ ...constraints, latestEndTime: e.target.value || '22:00' })}
              className="rehearsal-time-input"
            />
          </div>

          <label className="rehearsal-toggle-label">
            <input
              id="rehearsal-allow-weekends"
              type="checkbox"
              checked={Boolean(constraints.allowWeekends)}
              onChange={(e) => onChangeConstraints({ ...constraints, allowWeekends: e.target.checked })}
              className="rehearsal-checkbox"
            />
            <span>Weekends allowed</span>
          </label>

          <label className="rehearsal-toggle-label">
            <input
              id="rehearsal-allow-postpone"
              type="checkbox"
              checked={Boolean(constraints.allowPostpone)}
              onChange={(e) => onChangeConstraints({ ...constraints, allowPostpone: e.target.checked })}
              className="rehearsal-checkbox"
            />
            <span>Postponing allowed</span>
          </label>
        </div>

        {movableTasks.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginTop: '4px' }}>
            <div style={{ fontSize: '13px', fontWeight: '500', color: 'var(--text-secondary)' }}>
              Per-task &ldquo;don&apos;t move&rdquo; rules
            </div>
            <div className="rehearsal-task-chips" role="group" aria-label="Protect tasks from moving">
              {movableTasks.map((task) => {
                const isProtected = protectedSet.has(task.task_id)
                const isUrgent = task.priority === 'urgent'
                return (
                  <button
                    key={task.task_id}
                    type="button"
                    aria-pressed={isProtected}
                    onClick={() => toggleProtectedTask(task.task_id)}
                    className={`rehearsal-protect-btn${isProtected ? ' is-protected' : ''}`}
                    aria-label={`${task.title}: ${isProtected ? "Don't move" : isUrgent ? 'Urgent, can move' : 'Can move'}`}
                  >
                    {isProtected ? (
                      <Lock size={14} strokeWidth={1.8} aria-hidden="true" />
                    ) : (
                      <Unlock size={14} strokeWidth={1.8} aria-hidden="true" />
                    )}
                    <span className="rehearsal-protect-title">{task.title}</span>
                    <span className="rehearsal-protect-tag">
                      {isProtected ? "Don't move" : isUrgent ? 'Urgent' : 'Can move'}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        )}
      </fieldset>

      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>

      {stale && optionsData && !loading && (
        <div role="note" className="helper-text" style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '8px 12px', borderRadius: '6px', background: 'var(--bg-card-soft)', border: '1px solid var(--border)' }}>
          <Info size={15} strokeWidth={1.8} aria-hidden="true" />
          <span>Your rules changed — select Find fixes to refresh these options.</span>
        </div>
      )}

      {panelState === 'loading' && (
        <SkeletonRegion label="Searching for fewest edits within your rules" className="sk-tab">
          <div className="rehearsal-options-grid">
            <div className="sk-card">
              <SkeletonBlock width="40%" height={18} />
              <div style={{ height: '10px' }} />
              <SkeletonText lines={3} />
            </div>
            <div className="sk-card">
              <SkeletonBlock width="45%" height={18} />
              <div style={{ height: '10px' }} />
              <SkeletonText lines={3} />
            </div>
          </div>
        </SkeletonRegion>
      )}

      {panelState === 'error' && (
        <div
          role="alert"
          style={{
            background: 'var(--danger-bg)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-card)',
            padding: '14px 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '10px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--danger-text)' }}>
            <AlertTriangle size={17} strokeWidth={1.8} aria-hidden="true" />
            <span style={{ fontWeight: '500' }}>{error}</span>
          </div>
          <button type="button" onClick={onFindFixes} className="btn-secondary" style={{ minHeight: '44px', minWidth: '44px' }}>
            Try again
          </button>
        </div>
      )}

      {panelState === 'empty' && (
        <div
          role="status"
          style={{
            background: 'var(--bg-card-soft)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-card)',
            padding: '16px 18px',
            display: 'flex',
            flexDirection: 'column',
            gap: '8px',
          }}
        >
          <h3 style={{ fontSize: '14.5px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
            No change within your rules helps
          </h3>
          {relaxations.length > 0 ? (
            <>
              <p className="helper-text" style={{ margin: 0 }}>
                Relaxing one of these rules would raise your odds:
              </p>
              <ul style={{ margin: 0, paddingLeft: '18px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                {relaxations.map((rel, idx) => (
                  <li key={`${rel.rule}-${idx}`} style={{ fontSize: '13px', color: 'var(--text-primary)' }}>
                    <strong>{rel.label}:</strong> {rel.reason}
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className="helper-text" style={{ margin: 0 }}>
              Even relaxing your finish time, weekend, or postpone rules did not produce a reliable improvement.
            </p>
          )}
        </div>
      )}

      {panelState === 'ready' && (
        <ul className="rehearsal-options-grid" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
          {cards.map((card) => (
            <li
              key={card.optionId}
              className="rehearsal-option-card"
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                <span className="rehearsal-option-badge">
                  {card.editCount} {card.editCount === 1 ? 'edit' : 'edits'}
                </span>
                <span className="mono" style={{ fontSize: '12.5px', fontWeight: '600', color: 'var(--guide-green-text)' }}>
                  {card.liftText} better odds
                </span>
              </div>

              <div
                aria-label={`Deadline odds from ${card.beforeOddsText} to ${card.afterOdds.text}`}
                style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '8px', fontSize: '18px', fontWeight: '600' }}
              >
                <span className="mono" style={{ color: 'var(--text-secondary)' }}>{card.beforeOddsText}</span>
                <ArrowRight size={16} strokeWidth={2} style={{ color: 'var(--text-muted)' }} aria-hidden="true" />
                <span className="mono" style={{ color: 'var(--guide-green-text)' }}>{card.afterOdds.text}</span>
              </div>

              <div className="helper-text" style={{ fontSize: '12px' }}>
                {card.breakSummary.hasBreak
                  ? `Still riskiest: ${card.breakSummary.dayLabel} (${card.breakSummary.probText} of simulated weeks)`
                  : 'No missed deadlines in the simulated weeks'}
              </div>

              <ul style={{ margin: 0, paddingLeft: '18px', display: 'flex', flexDirection: 'column', gap: '5px' }}>
                {card.edits.map((edit) => (
                  <li key={edit.key} style={{ fontSize: '13.5px', color: 'var(--text-primary)', lineHeight: 1.4 }}>
                    {edit.description}
                  </li>
                ))}
              </ul>

              <div style={{ marginTop: 'auto', paddingTop: '8px', borderTop: '1px solid var(--border)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
                <span className="helper-text" style={{ fontSize: '11.5px' }}>
                  Preview only — nothing is applied yet.
                </span>
                <button
                  type="button"
                  onClick={() => onRequestApply?.(card)}
                  className="btn-primary-amber"
                  style={{ minHeight: '44px', minWidth: '44px', fontSize: '13px' }}
                >
                  <Check size={15} strokeWidth={2} aria-hidden="true" />
                  <span>Apply this fix</span>
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
