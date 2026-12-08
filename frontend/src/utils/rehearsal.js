// Pure formatting and grouping helpers for the Week Rehearsal view.

import { zonedDateKey } from './userTimezone.js'

export const PRIOR_ESTIMATE_LABEL = 'prior-based estimate'

export function formatPercent(prob) {
  if (prob === null || prob === undefined || prob === '') return '—'
  const num = Number(prob)
  if (!Number.isFinite(num)) return '—'
  const clamped = Math.max(0, Math.min(1, num))
  return `${Math.round(clamped * 100)}%`
}

export function formatOddsRange(wilson90, pointProb = null) {
  const hasLow = wilson90?.low !== null && wilson90?.low !== undefined && wilson90?.low !== ''
  const hasHigh = wilson90?.high !== null && wilson90?.high !== undefined && wilson90?.high !== ''
  const lowRaw = hasLow ? Number(wilson90.low) : NaN
  const highRaw = hasHigh ? Number(wilson90.high) : NaN
  const hasPoint = pointProb !== null && pointProb !== undefined && pointProb !== ''
  const pointRaw = hasPoint ? Number(pointProb) : NaN
  if (!Number.isFinite(lowRaw) || !Number.isFinite(highRaw)) {
    const fallback = Number.isFinite(pointRaw) ? formatPercent(pointRaw) : '—'
    return {
      text: fallback,
      lowPct: null,
      highPct: null,
      pointPct: Number.isFinite(pointRaw) ? Math.round(Math.max(0, Math.min(1, pointRaw)) * 100) : null,
      label: PRIOR_ESTIMATE_LABEL,
    }
  }
  const lowPct = Math.round(Math.max(0, Math.min(1, lowRaw)) * 100)
  const highPct = Math.round(Math.max(0, Math.min(1, highRaw)) * 100)
  const lo = Math.min(lowPct, highPct)
  const hi = Math.max(lowPct, highPct)
  const pointPct = Number.isFinite(pointRaw)
    ? Math.round(Math.max(0, Math.min(1, pointRaw)) * 100)
    : Math.round((lo + hi) / 2)
  const text = lo === hi ? `${lo}%` : `${lo}–${hi}%`
  return {
    text,
    lowPct: lo,
    highPct: hi,
    pointPct,
    label: PRIOR_ESTIMATE_LABEL,
  }
}

export function formatDayLabel(isoDate) {
  if (!isoDate || typeof isoDate !== 'string') {
    return { weekday: 'Day', dateShort: '', fullLabel: 'Unknown day' }
  }
  const datePart = isoDate.slice(0, 10)
  const parsed = new Date(`${datePart}T12:00:00Z`)
  if (Number.isNaN(parsed.getTime())) {
    return { weekday: datePart, dateShort: '', fullLabel: datePart }
  }
  const weekday = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'UTC' }).format(parsed)
  const dateShort = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }).format(parsed)
  return {
    weekday,
    dateShort,
    fullLabel: `${weekday}, ${dateShort}`,
  }
}

export function formatTimeRange(startIso, endIso, timeZone = 'UTC') {
  const fmt = (iso) => {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return ''
    try {
      return new Intl.DateTimeFormat('en-US', {
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
        timeZone: timeZone || 'UTC',
      }).format(d)
    } catch {
      return new Intl.DateTimeFormat('en-US', {
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
        timeZone: 'UTC',
      }).format(d)
    }
  }
  const s = fmt(startIso)
  const e = fmt(endIso)
  if (s && e) return `${s}–${e}`
  return s || e || 'Scheduled'
}

export function formatBreakDaySummary(mostLikelyBreakDay, breakDayProbabilities = {}) {
  if (!mostLikelyBreakDay) {
    return {
      hasBreak: false,
      dateKey: null,
      dayLabel: 'No break day expected',
      badgeText: 'All 7 days clear',
      probText: '0%',
    }
  }
  const { fullLabel } = formatDayLabel(mostLikelyBreakDay)
  const prob = breakDayProbabilities?.[mostLikelyBreakDay] ?? 0
  return {
    hasBreak: true,
    dateKey: mostLikelyBreakDay,
    dayLabel: fullLabel,
    badgeText: 'Likely break day',
    probText: formatPercent(prob),
  }
}

export function groupSampleBlocksByDay(
  horizonDays = [],
  scheduledBlocks = [],
  breakDayProbabilities = {},
  mostLikelyBreakDay = null,
  timeZone = 'UTC'
) {
  const byDay = new Map()
  for (const dayKey of horizonDays) {
    byDay.set(dayKey, [])
  }

  for (const block of Array.isArray(scheduledBlocks) ? scheduledBlocks : []) {
    if (!block?.scheduled_start) continue
    const key = zonedDateKey(block.scheduled_start, timeZone || 'UTC')
    if (!byDay.has(key)) {
      byDay.set(key, [])
    }
    byDay.get(key).push({
      taskId: block.task_id ?? null,
      title: block.title || 'Untitled task',
      domain: String(block.domain || 'general').toLowerCase(),
      priority: String(block.priority || 'medium').toLowerCase(),
      durationMinutes: Number(block.duration_minutes) || 60,
      scheduledStart: block.scheduled_start,
      scheduledEnd: block.scheduled_end,
      timeLabel: formatTimeRange(block.scheduled_start, block.scheduled_end, timeZone),
      hasDeadline: Boolean(block.has_deadline),
    })
  }

  const orderedKeys = horizonDays.length > 0 ? [...horizonDays] : Array.from(byDay.keys()).sort()
  return orderedKeys.map((dateKey) => {
    const { weekday, dateShort, fullLabel } = formatDayLabel(dateKey)
    const blocks = (byDay.get(dateKey) || []).slice().sort((a, b) => {
      return new Date(a.scheduledStart).getTime() - new Date(b.scheduledStart).getTime()
    })
    const breakProb = Number(breakDayProbabilities?.[dateKey] ?? 0)
    const isBreakDay = Boolean(mostLikelyBreakDay && dateKey === mostLikelyBreakDay)
    return {
      dateKey,
      weekday,
      dateShort,
      fullLabel,
      isBreakDay,
      breakProb,
      breakProbText: formatPercent(breakProb),
      blocks,
    }
  })
}

export function formatTaskRiskList(perTaskMissProb = []) {
  const items = Array.isArray(perTaskMissProb) ? perTaskMissProb : []
  return items
    .map((item) => {
      const missProb = Math.max(0, Math.min(1, Number(item.miss_probability ?? 0)))
      let riskLevel = 'clear'
      let riskLabel = 'On track'
      if (missProb >= 0.5) {
        riskLevel = 'high'
        riskLabel = 'High risk'
      } else if (missProb >= 0.15) {
        riskLevel = 'medium'
        riskLabel = 'Moderate risk'
      } else if (missProb > 0) {
        riskLevel = 'low'
        riskLabel = 'Low risk'
      }
      const dueRaw = item.due_at || item.due_date || null
      const dueLabel = dueRaw ? formatDayLabel(String(dueRaw).slice(0, 10)).fullLabel : 'No deadline'
      return {
        taskId: item.task_id ?? item.task_key,
        title: item.title || 'Untitled task',
        domain: String(item.domain || 'general').toLowerCase(),
        priority: String(item.priority || 'medium').toLowerCase(),
        durationMinutes: Number(item.duration_minutes) || 60,
        dueLabel,
        missProb,
        missPctText: formatPercent(missProb),
        riskLevel,
        riskLabel,
      }
    })
    .sort((a, b) => {
      if (b.missProb !== a.missProb) return b.missProb - a.missProb
      return String(a.title).localeCompare(String(b.title))
    })
}

export function getRehearsalViewState({ loading, error, data }) {
  if (loading) return 'loading'
  if (error) return 'error'
  if (!data) return 'idle'
  const totalOpen = Number(data.total_open_tasks ?? 0)
  const considered = Number(data.considered_tasks ?? 0)
  if (totalOpen === 0 && considered === 0) return 'empty'
  return 'ready'
}
