// Week Rehearsal API Client

import { API_BASE, getAuthHeaders, fetchWithGuestRetry } from './baseClient.js'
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
