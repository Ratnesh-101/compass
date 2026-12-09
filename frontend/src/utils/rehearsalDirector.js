// Pure helpers for Week 5 Rehearsal Director rules, chips, confirm diff, and undo summary.

import { DEFAULT_REHEARSAL_CONSTRAINTS, normalizeHHMM } from './rehearsal.js'

export function mergeServerConstraints(serverConstraints, current = DEFAULT_REHEARSAL_CONSTRAINTS) {
  if (!serverConstraints || typeof serverConstraints !== 'object') return current
  return {
    latestEndTime: normalizeHHMM(serverConstraints.latest_end_time, current.latestEndTime || '22:00'),
    allowWeekends: serverConstraints.allow_weekends ?? current.allowWeekends ?? true,
    allowPostpone: serverConstraints.allow_postpone ?? current.allowPostpone ?? true,
    protectedTaskIds: Array.isArray(serverConstraints.protected_task_ids)
      ? serverConstraints.protected_task_ids.filter((id) => Number.isInteger(Number(id))).map(Number)
      : [...(current.protectedTaskIds || [])],
  }
}

export function removeRuleChipFromConstraints(chip, constraints = DEFAULT_REHEARSAL_CONSTRAINTS) {
  const next = {
    ...DEFAULT_REHEARSAL_CONSTRAINTS,
    ...constraints,
    protectedTaskIds: Array.isArray(constraints?.protectedTaskIds) ? [...constraints.protectedTaskIds] : [],
  }
  if (!chip || !chip.kind) return next
  if (chip.kind === 'latest_end_time') {
    next.latestEndTime = DEFAULT_REHEARSAL_CONSTRAINTS.latestEndTime
  } else if (chip.kind === 'allow_weekends') {
    next.allowWeekends = true
  } else if (chip.kind === 'allow_postpone') {
    next.allowPostpone = true
  } else if (chip.kind === 'protected_task') {
    const targetId = Number(chip.task_id ?? chip.value)
    next.protectedTaskIds = next.protectedTaskIds.filter((id) => Number(id) !== targetId)
  }
  return next
}

export function stripChipFragmentFromRulesText(rulesText = '', chip = null) {
  if (typeof rulesText !== 'string' || !rulesText.trim()) return ''
  const fragment = chip?.fragment
  if (!fragment || typeof fragment !== 'string') return rulesText.trim()
  const escaped = fragment.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const re = new RegExp(`(?:^|[,;\\n]|\\band\\b)\\s*${escaped}\\s*(?=$|[,;\\n]|\\band\\b)`, 'i')
  let next = rulesText.replace(re, '')
  next = next.replace(/\s*,\s*/g, ', ').replace(/\s*;\s*/g, '; ')
  next = next.replace(/(?:,\s*){2,}/g, ', ').replace(/(?:;\s*){2,}/g, '; ')
  next = next.replace(/^[\s,;]+|[\s,;]+$/g, '')
  next = next.replace(/^\s*\band\b\s*|\s*\band\b\s*$/gi, '')
  return next.replace(/^[\s,;]+|[\s,;]+$/g, '').replace(/\s{2,}/g, ' ')
}

export function optionTouchesPreferences(option) {
  const edits = Array.isArray(option?.rawEdits)
    ? option.rawEdits
    : Array.isArray(option?.edits)
    ? option.edits
    : []
  return edits.some((e) => e?.type === 'add_evening_block' || e?.type === 'add_weekend_day')
}

export function formatConfirmChangeLines(option) {
  const edits = Array.isArray(option?.rawEdits)
    ? option.rawEdits
    : Array.isArray(option?.edits)
    ? option.edits
    : []
  return edits.map((edit, idx) => {
    if (edit?.type === 'postpone_task') {
      const title = edit.title || `Task #${edit.task_id}`
      const oldDue = edit.old_due ? String(edit.old_due).slice(0, 10) : null
      const newDue = edit.new_due_date || ''
      return {
        key: `postpone-${edit.task_id ?? idx}`,
        kind: 'task',
        title: `Postpone "${title}"`,
        detail: oldDue ? `Due date changes from ${oldDue} to ${newDue}` : `Due date set to ${newDue}`,
      }
    }
    if (edit?.type === 'add_evening_block') {
      return {
        key: `evening-${edit.date ?? idx}`,
        kind: 'preferences',
        title: edit.description || `Extend weekday evening hours to ${edit.end_time}`,
        detail: `Updates your saved work end time to ${edit.end_time} (affects future weeks too).`,
      }
    }
    if (edit?.type === 'add_weekend_day') {
      const dayName = edit.weekday || 'Weekend day'
      return {
        key: `weekend-${edit.date ?? idx}`,
        kind: 'preferences',
        title: edit.description || `Add ${dayName} as a working day`,
        detail: `Adds ${dayName} to your saved working days (affects future weeks too).`,
      }
    }
    return {
      key: `edit-${idx}`,
      kind: 'other',
      title: edit?.description || 'Schedule update',
      detail: '',
    }
  })
}

export function formatApplyResultSummary(result) {
  if (!result) return ''
  if (result.undone) {
    return result.undoMessage || 'Undid schedule changes and restored previous tasks and preferences.'
  }
  const count = Number(result.applied_count ?? result.changes?.length ?? 0)
  const base = result.summary || `Applied ${count} schedule ${count === 1 ? 'change' : 'changes'}.`
  if (result.preferences_updated) {
    return `${base} Saved scheduling preferences were updated (affects future weeks too).`
  }
  return base
}
