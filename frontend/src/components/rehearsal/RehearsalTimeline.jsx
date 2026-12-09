import React, { useState, useEffect, useCallback, useMemo } from 'react'
import { Play, Pause, RotateCcw, AlertTriangle, Clock } from 'lucide-react'
import {
  PLAYBACK_STEP_MS,
  createIdlePlaybackState,
  startPlaybackState,
  stepPlaybackState,
  pausePlaybackState,
  resumePlaybackState,
  getPlaybackAnnouncement,
} from '../../utils/rehearsal'

function usePrefersReducedMotion() {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  })

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return undefined
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = (e) => setReduced(Boolean(e.matches))
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', onChange)
      return () => mq.removeEventListener('change', onChange)
    }
    mq.addListener(onChange)
    return () => mq.removeListener(onChange)
  }, [])

  return reduced
}

export default function RehearsalTimeline({ data, timelineDays, unplacedTasks }) {
  const reducedMotion = usePrefersReducedMotion()
  const [playback, setPlayback] = useState(() => createIdlePlaybackState(timelineDays))

  useEffect(() => {
    setPlayback(createIdlePlaybackState(timelineDays))
  }, [timelineDays])

  useEffect(() => {
    if (reducedMotion && playback.status === 'playing') {
      setPlayback(startPlaybackState(timelineDays, true))
      return undefined
    }
    if (playback.status !== 'playing' || reducedMotion) return undefined
    const timer = window.setTimeout(() => {
      setPlayback((prev) => stepPlaybackState(prev, timelineDays, false))
    }, PLAYBACK_STEP_MS)
    return () => window.clearTimeout(timer)
  }, [playback, timelineDays, reducedMotion])

  const handlePlayOrReplay = useCallback(() => {
    setPlayback(startPlaybackState(timelineDays, reducedMotion))
  }, [timelineDays, reducedMotion])

  const handlePause = useCallback(() => {
    setPlayback((prev) => pausePlaybackState(prev))
  }, [])

  const handleResume = useCallback(() => {
    setPlayback((prev) => resumePlaybackState(prev, timelineDays, reducedMotion))
  }, [timelineDays, reducedMotion])

  const handleShowAll = useCallback(() => {
    setPlayback(createIdlePlaybackState(timelineDays))
  }, [timelineDays])

  const handleSectionKeyDown = useCallback(
    (e) => {
      if (e.key === 'Escape' && playback.status !== 'idle') {
        e.stopPropagation()
        handleShowAll()
      }
    },
    [playback.status, handleShowAll]
  )

  const announcement = useMemo(() => getPlaybackAnnouncement(playback, timelineDays), [playback, timelineDays])
  const visibleCount = reducedMotion ? timelineDays.length : playback.visibleCount
  const isPlayingOrPaused = playback.status === 'playing' || playback.status === 'paused'

  return (
    <section
      aria-label="Sample 7-day timeline"
      onKeyDown={handleSectionKeyDown}
      style={{
        background: 'var(--bg-card)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius-card)',
        padding: '18px 20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '14px',
        minWidth: 0,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
        <div>
          <h2 style={{ fontSize: '15px', fontWeight: '600', margin: 0 }}>
            Sample 7-Day Timeline ({data.sample_timeline?.is_failing_run ? 'representative failing run' : 'sample feasible run'})
          </h2>
          <p className="helper-text" style={{ marginTop: '2px' }}>
            One simulated week (#{(data.sample_timeline?.run_index ?? 0) + 1}) showing where work could land. In it, tasks can take
            longer or shorter than your estimate, so a block may not match the time you planned.
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
          {playback.status === 'idle' && (
            <button
              type="button"
              onClick={handlePlayOrReplay}
              className="btn-secondary"
              style={{ minHeight: '44px', minWidth: '44px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <Play size={14} strokeWidth={1.8} aria-hidden="true" />
              <span>Play the week</span>
            </button>
          )}

          {playback.status === 'playing' && (
            <button
              type="button"
              onClick={handlePause}
              className="btn-secondary"
              aria-pressed="true"
              style={{ minHeight: '44px', minWidth: '44px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <Pause size={14} strokeWidth={1.8} aria-hidden="true" />
              <span>Pause</span>
            </button>
          )}

          {playback.status === 'paused' && (
            <button
              type="button"
              onClick={handleResume}
              className="btn-secondary"
              style={{ minHeight: '44px', minWidth: '44px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <Play size={14} strokeWidth={1.8} aria-hidden="true" />
              <span>Resume</span>
            </button>
          )}

          {(isPlayingOrPaused || playback.status === 'stopped') && (
            <button
              type="button"
              onClick={handlePlayOrReplay}
              className="btn-secondary"
              style={{ minHeight: '44px', minWidth: '44px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              <RotateCcw size={14} strokeWidth={1.8} aria-hidden="true" />
              <span>Replay</span>
            </button>
          )}

          {playback.status !== 'idle' && visibleCount < timelineDays.length && (
            <button
              type="button"
              onClick={handleShowAll}
              className="btn-secondary"
              style={{ minHeight: '44px', minWidth: '44px' }}
            >
              Show full week
            </button>
          )}
        </div>
      </div>

      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>

      {playback.status !== 'idle' && announcement && (
        <div
          style={{
            fontSize: '12.5px',
            fontWeight: '500',
            padding: '6px 10px',
            borderRadius: '6px',
            background: playback.status === 'stopped' && timelineDays[playback.currentIndex]?.isBreakDay
              ? 'var(--danger-bg)'
              : 'var(--bg-card-soft)',
            color: playback.status === 'stopped' && timelineDays[playback.currentIndex]?.isBreakDay
              ? 'var(--danger-text)'
              : 'var(--text-secondary)',
            border: '1px solid var(--border)',
          }}
        >
          {announcement}
        </div>
      )}

      <div className="rehearsal-week-grid">
        {timelineDays.map((day, dayIdx) => {
          const isRevealed = dayIdx < visibleCount
          const isActiveStep = playback.status !== 'idle' && dayIdx === playback.currentIndex
          const isBreakEmphasized = day.isBreakDay && playback.status === 'stopped' && dayIdx === playback.currentIndex
          const cardClasses = [
            'rehearsal-day-card',
            !isRevealed ? 'rehearsal-day-card--unrevealed' : '',
            isActiveStep && !isBreakEmphasized ? 'rehearsal-day-card--active' : '',
            isBreakEmphasized ? 'rehearsal-day-card--break-emphasis' : '',
          ]
            .filter(Boolean)
            .join(' ')

          return (
            <article
              key={day.dateKey}
              className={cardClasses}
              aria-hidden={!isRevealed}
              aria-label={`${day.fullLabel}${day.isBreakDay ? ', riskiest day' : ''}`}
              style={{
                background: day.isBreakDay && isRevealed ? 'var(--danger-bg)' : 'var(--bg-card-soft)',
                border: isBreakEmphasized
                  ? '2px solid var(--danger-text)'
                  : day.isBreakDay && isRevealed
                    ? '2px dashed var(--danger-text)'
                    : '1px solid var(--border)',
                borderRadius: 'var(--radius-card)',
                padding: '12px',
                display: 'flex',
                flexDirection: 'column',
                gap: '8px',
                minWidth: 0,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', flexWrap: 'wrap', gap: '4px' }}>
                <div>
                  <h3 style={{ fontSize: '13px', fontWeight: '600', margin: 0, color: day.isBreakDay && isRevealed ? 'var(--danger-text)' : 'var(--text-primary)' }}>
                    {day.weekday}
                  </h3>
                  <div style={{ fontSize: '12px', color: day.isBreakDay && isRevealed ? 'var(--danger-text)' : 'var(--text-muted)' }}>
                    {day.dateShort}
                  </div>
                </div>
                {day.isBreakDay ? (
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: '4px',
                      fontSize: '11px',
                      fontWeight: '600',
                      padding: '2px 6px',
                      borderRadius: '4px',
                      background: 'var(--bg-card)',
                      border: '1px solid var(--danger-text)',
                      color: 'var(--danger-text)',
                    }}
                  >
                    <AlertTriangle size={11} strokeWidth={2} aria-hidden="true" />
                    <span title="Share of simulated weeks whose first missed deadline fell on this day">Riskiest ({day.breakProbText})</span>
                  </span>
                ) : day.breakProb > 0 ? (
                  <span className="helper-text" style={{ fontSize: '11px' }}>
                    {day.breakProbText} first miss
                  </span>
                ) : null}
              </div>

              {!isRevealed ? (
                <p className="helper-text" style={{ fontSize: '12px', marginTop: '4px' }}>
                  Pending…
                </p>
              ) : day.blocks.length === 0 ? (
                <p className="helper-text" style={{ fontSize: '12px', marginTop: '4px' }}>
                  No blocks placed
                </p>
              ) : (
                <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: '6px', margin: 0, padding: 0 }}>
                  {day.blocks.map((block, idx) => (
                    <li
                      key={`${block.taskId ?? 'b'}-${block.part ?? 1}-${idx}`}
                      style={{
                        background: 'var(--bg-card)',
                        border: '1px solid var(--border)',
                        borderRadius: '6px',
                        padding: '7px 8px',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '4px',
                        minWidth: 0,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '6px', minWidth: 0 }}>
                        <span className={`domain-swatch swatch-${block.domain || 'general'}`} style={{ marginTop: '4px', flexShrink: 0 }} aria-hidden="true" />
                        <span className="rehearsal-block-title" title={block.title}>
                          {block.title}
                        </span>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '4px', fontSize: '11.5px', color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
                        <Clock size={11} strokeWidth={1.8} style={{ flexShrink: 0 }} aria-hidden="true" />
                        <span className="mono">{block.timeLabel}</span>
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)', paddingLeft: '15px' }}>
                        {block.durationMinutes}m{block.parts > 1 ? ` · Part ${block.part}/${block.parts}` : ''}
                      </div>
                      {block.durationNote && (
                        <div style={{ fontSize: '11px', color: 'var(--amber-text)', paddingLeft: '15px', whiteSpace: 'normal' }}>
                          {block.durationNote}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </article>
          )
        })}
      </div>

      {unplacedTasks.length > 0 && (
        <div
          aria-label="Tasks that could not be placed in sample run"
          style={{
            borderTop: '1px solid var(--border)',
            paddingTop: '12px',
            display: 'flex',
            flexDirection: 'column',
            gap: '8px',
          }}
        >
          <h3 style={{ fontSize: '13.5px', fontWeight: '600', color: 'var(--danger-text)', margin: 0 }}>
            Could not be placed in this sample run ({unplacedTasks.length})
          </h3>
          <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: '6px', margin: 0, padding: 0 }}>
            {unplacedTasks.map((item) => (
              <li
                key={item.key}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: '8px',
                  padding: '8px 10px',
                  borderRadius: '6px',
                  background: 'var(--danger-bg)',
                  border: '1px solid var(--border)',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: '8px', minWidth: 0 }}>
                  <span className={`domain-swatch swatch-${item.domain || 'general'}`} style={{ marginTop: '5px', flexShrink: 0 }} aria-hidden="true" />
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--text-primary)' }}>
                      {item.title}
                    </div>
                    <div className="helper-text" style={{ fontSize: '12px' }}>
                      {item.reason}
                    </div>
                  </div>
                </div>
                <div style={{ fontSize: '12px', fontWeight: '600', color: 'var(--danger-text)', overflowWrap: 'anywhere' }}>
                  {item.durationMinutes}m unplaced{item.partSummary ? ` (${item.partSummary})` : ''} · Due: {item.dueLabel}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
