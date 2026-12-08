// Week Rehearsal API Client

import { API_BASE, getAuthHeaders, fetchWithGuestRetry } from './baseClient.js'
import { getUserTimeZone } from '../utils/userTimezone.js'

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
    const err = await res.json().catch(() => ({}))
    const detail = typeof err.detail === 'string' ? err.detail : err.message
    throw new Error(detail || `Rehearsal failed (HTTP ${res.status})`)
  }
  return await res.json()
}
