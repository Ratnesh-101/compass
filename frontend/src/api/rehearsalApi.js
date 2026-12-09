// Week Rehearsal API Client

import { API_BASE, getAuthHeaders, fetchWithGuestRetry, ensureGuestSession } from './baseClient.js'
import { getUserTimeZone } from '../utils/userTimezone.js'

async function parseRehearsalError(res, fallbackPrefix) {
  const err = await res.json().catch(() => ({}))
  let detail = typeof err.detail === 'string' ? err.detail : err.message
  if (!detail && Array.isArray(err.detail) && err.detail.length > 0) {
    detail = err.detail.map((item) => item?.msg).filter(Boolean).join('; ')
  }
  return new Error(detail || `${fallbackPrefix} (HTTP ${res.status})`)
}

export async function runWeekRehearsal({ runs = 200, seed = 42, domain = null, includeDemo = false } = {}) {
  const tz = getUserTimeZone()
  const params = new URLSearchParams({ tz })
  const payload = {
    runs,
    seed,
    tz,
    include_demo: Boolean(includeDemo),
  }
  if (domain && domain !== 'all') {
    payload.domain = domain
  }

  const res = await fetchWithGuestRetry(`${API_BASE}/api/rehearsal/run?${params.toString()}`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
    timeoutMs: 25000,
  })

  if (!res.ok) {
    throw await parseRehearsalError(res, 'Rehearsal failed')
  }
  return await res.json()
}

export async function fetchRehearsalOptions({
  runs = 200,
  seed = 42,
  domain = null,
  includeDemo = false,
  constraints = {},
  rulesText = '',
} = {}) {
  const tz = getUserTimeZone()
  const params = new URLSearchParams({ tz })
  const payload = {
    runs,
    seed,
    tz,
    include_demo: Boolean(includeDemo),
    constraints: {
      latest_end_time: constraints.latest_end_time || constraints.latestEndTime || '22:00',
      protected_task_ids: Array.isArray(constraints.protected_task_ids ?? constraints.protectedTaskIds)
        ? (constraints.protected_task_ids ?? constraints.protectedTaskIds)
        : [],
      allow_weekends: constraints.allow_weekends ?? constraints.allowWeekends ?? true,
      allow_postpone: constraints.allow_postpone ?? constraints.allowPostpone ?? true,
    },
  }
  if (domain && domain !== 'all') {
    payload.domain = domain
  }
  if (typeof rulesText === 'string' && rulesText.trim()) {
    payload.rules_text = rulesText.trim()
  }

  const res = await fetchWithGuestRetry(`${API_BASE}/api/rehearsal/options?${params.toString()}`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
    timeoutMs: 30000,
  })

  if (!res.ok) {
    throw await parseRehearsalError(res, 'Could not find rehearsal fixes')
  }
  return await res.json()
}

export async function applyRehearsalOption({
  edits = [],
  constraints = {},
  optionId = null,
} = {}) {
  const tz = getUserTimeZone()
  const params = new URLSearchParams({ tz })
  const payload = {
    edits: Array.isArray(edits) ? edits : [],
    constraints: {
      latest_end_time: constraints.latest_end_time || constraints.latestEndTime || '22:00',
      protected_task_ids: Array.isArray(constraints.protected_task_ids ?? constraints.protectedTaskIds)
        ? (constraints.protected_task_ids ?? constraints.protectedTaskIds)
        : [],
      allow_weekends: constraints.allow_weekends ?? constraints.allowWeekends ?? true,
      allow_postpone: constraints.allow_postpone ?? constraints.allowPostpone ?? true,
    },
    tz,
  }
  if (optionId) {
    payload.option_id = optionId
  }

  const res = await fetchWithGuestRetry(`${API_BASE}/api/rehearsal/apply?${params.toString()}`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
    timeoutMs: 20000,
  })

  if (!res.ok) {
    throw await parseRehearsalError(res, 'Could not apply rehearsal fix')
  }
  return await res.json()
}

export async function undoRehearsalApply({ auditLogId = null } = {}) {
  const payload = auditLogId != null ? { audit_log_id: auditLogId } : {}
  const res = await fetchWithGuestRetry(`${API_BASE}/api/rehearsal/undo`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
    timeoutMs: 20000,
  })

  if (!res.ok) {
    throw await parseRehearsalError(res, 'Could not undo rehearsal fix')
  }
  return await res.json()
}

export async function fetchRehearsalHistory({ limit = 20 } = {}) {
  // Runs on first paint: wait for the guest session so a new visitor does not get a 401.
  await ensureGuestSession()
  const params = new URLSearchParams({ limit: String(limit) })
  const res = await fetchWithGuestRetry(`${API_BASE}/api/rehearsal/history?${params.toString()}`, {
    method: 'GET',
    headers: getAuthHeaders(),
    timeoutMs: 15000,
  })

  if (!res.ok) {
    throw await parseRehearsalError(res, 'Could not load rehearsal history')
  }
  return await res.json()
}

export async function loadRehearsalSampleWeek() {
  // Often the first thing a new visitor clicks: make sure the guest session exists.
  await ensureGuestSession()
  const tz = getUserTimeZone()
  const params = new URLSearchParams({ tz })
  const res = await fetchWithGuestRetry(`${API_BASE}/api/rehearsal/sample?${params.toString()}`, {
    method: 'POST',
    headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ tz }),
    timeoutMs: 20000,
  })

  if (!res.ok) {
    throw await parseRehearsalError(res, 'Could not load sample week')
  }
  return await res.json()
}
