// Joins Radar listings with the user's Career applications so a card for a listing that was
// already prepared (for example by "Prepare my top 3") shows its application, not "Prepare".
// Pure functions, no React.
import { stageLabel, stageOfStatus } from './applicationStages.js'

/** hostname + path of an http(s) URL, lower-cased, without a trailing slash. '' if not a URL. */
export function listingUrlKey(url) {
  if (typeof url !== 'string' || !url.trim()) return ''
  try {
    const u = new URL(url.trim())
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return ''
    const host = u.hostname.toLowerCase().replace(/^www\./, '')
    const path = u.pathname.replace(/\/+$/, '').toLowerCase()
    return `${host}${path}${u.search.toLowerCase()}`
  } catch {
    return ''
  }
}

function listingUrlKeys(opp) {
  const keys = [opp?.official_application_url, opp?.canonical_url]
    .map(listingUrlKey)
    .filter(key => key && /[/?]/.test(key))
  return keys
}

/** The existing application for a listing: by id first, then by URL. Returns null if none. */
export function findApplicationForOpportunity(opp, apps) {
  if (!opp || !Array.isArray(apps) || apps.length === 0) return null
  if (opp.career_application_id != null) {
    const byAppId = apps.find(a => a.id === opp.career_application_id)
    if (byAppId) return byAppId
  }
  const byOppId = apps.find(a => a.opportunity_id === opp.id || a.opportunity?.id === opp.id)
  if (byOppId) return byOppId
  const keys = listingUrlKeys(opp)
  if (keys.length === 0) return null
  return (
    apps.find(a => {
      const appKeys = listingUrlKeys(a.opportunity)
      return appKeys.some(k => keys.includes(k))
    }) || null
  )
}

/** Copy of the listing carrying its application's id/status/opportunity id (unchanged if none). */
export function withApplicationState(opp, apps) {
  const app = findApplicationForOpportunity(opp, apps)
  if (!app) return opp
  return {
    ...opp,
    career_application_id: app.id,
    career_application_status: app.status,
    career_application_opportunity_id: app.opportunity_id ?? app.opportunity?.id ?? opp.id,
  }
}

export function withApplicationStates(opps, apps) {
  if (!Array.isArray(opps) || !Array.isArray(apps) || apps.length === 0) return opps
  return opps.map(o => withApplicationState(o, apps))
}

export function hasCareerApplication(opp) {
  return opp?.career_application_id != null
}

/** Friendly stage label ("Preparing", "Applied", ...) for a listing's application, or ''. */
export function applicationStageText(opp) {
  if (!hasCareerApplication(opp)) return ''
  return stageLabel(stageOfStatus(opp.career_application_status))
}

/**
 * The opportunity the workspace must open. When the application lives on another row of the same
 * listing, open that row so Compass reuses the application instead of creating a second one.
 */
export function workspaceOpportunity(opp) {
  const target = opp?.career_application_opportunity_id
  if (target != null && target !== opp.id) return { ...opp, id: target }
  return opp
}
