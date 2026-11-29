import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  findApplicationForOpportunity,
  withApplicationState,
  withApplicationStates,
  workspaceOpportunity,
  applicationStageText,
  hasCareerApplication,
} from '../src/utils/radarApplicationLink.js'
import { blockedSection } from '../src/utils/applicationStages.js'
import { buildResumeIncompleteHint } from '../src/utils/careerPolishHelpers.js'
import { requirementLabel } from '../src/utils/careerUiHelpers.js'
import { getProfileBannerInfo } from '../src/utils/radarProfileBanner.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const src = rel => fs.readFileSync(path.resolve(here, '../src', rel), 'utf8')

function walk(dir, out = []) {
  for (const f of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, f.name)
    if (f.isDirectory()) walk(p, out)
    else if (/\.(jsx?|css)$/.test(f.name)) out.push(p)
  }
  return out
}

// --- 1. Radar cards follow existing applications -------------------------------------------
const app = { id: 9, opportunity_id: 5, status: 'PREPARING', opportunity: { id: 5, canonical_url: 'https://acme.example/jobs/5' } }

test('finds the application by opportunity id', () => {
  assert.equal(findApplicationForOpportunity({ id: 5 }, [app]), app)
  assert.equal(findApplicationForOpportunity({ id: 6, canonical_url: 'https://other.example/x/1' }, [app]), null)
})

test('finds the application by listing URL when the radar row is another copy of the listing', () => {
  const dupe = { id: 77, official_application_url: 'https://www.acme.example/jobs/5/' }
  assert.equal(findApplicationForOpportunity(dupe, [app]), app)
})

test('a bare company homepage never matches', () => {
  const homepage = { id: 80, canonical_url: 'https://acme.example/' }
  assert.equal(findApplicationForOpportunity(homepage, [{ ...app, opportunity: { id: 5, canonical_url: 'https://acme.example/' } }]), null)
})

test('joined listing carries the application state and opens the existing row', () => {
  const joined = withApplicationState({ id: 77, official_application_url: 'https://acme.example/jobs/5' }, [app])
  assert.equal(hasCareerApplication(joined), true)
  assert.equal(applicationStageText(joined), 'Preparing')
  assert.equal(workspaceOpportunity(joined).id, 5)
})

test('listing without an application is unchanged and opens as itself', () => {
  const opp = { id: 3 }
  assert.equal(withApplicationState(opp, [app]), opp)
  assert.equal(withApplicationStates([opp], null)[0], opp)
  assert.equal(hasCareerApplication(opp), false)
  assert.equal(workspaceOpportunity(opp), opp)
})

test('card shows Prepare only without an application and uses the career application', () => {
  const card = src('components/radar/RadarOpportunityCard.jsx')
  assert.match(card, /hasCareerApplication\(opportunity\)/)
  assert.match(card, /\{!hasApplication && \(/)
  assert.doesNotMatch(card, /\{!application_status && \(/)
  const radar = src('components/InternshipRadar.jsx')
  assert.match(radar, /withApplicationStates\(opportunities, careerApps\)/)
  assert.match(radar, /workspaceOpportunity\(withApplicationState\(opp, careerApps\)\)/)
})

// --- 2. Education prompt targets the Education section -------------------------------------
test('blocked application opens My resume at the section that is missing', () => {
  const app1 = { status: 'NEEDS_INFORMATION', missing_fields: ['Education section cannot be empty.'] }
  assert.equal(blockedSection(app1), 'education')
  assert.equal(blockedSection({ status: 'NEEDS_INFORMATION', missing_fields: ['projects'] }), 'projects')
  assert.equal(blockedSection({ status: 'SAVED', missing_fields: ['education'] }), null)
  const center = src('components/career/ApplicationCenter.jsx')
  assert.match(center, /onNavigateToResumeStudio\?\.\(blockedSection\(app\) \|\| undefined\)/)
})

// --- 3. Contrast and invalid CSS ------------------------------------------------------------
test('no invalid colour declarations like var(...)fff remain', () => {
  const bad = walk(path.resolve(here, '../src')).filter(f => fs.readFileSync(f, 'utf8').includes(')fff'))
  assert.deepEqual(bad, [])
})

test('My resume amber buttons use dark text', () => {
  const studio = src('components/career/ResumeStudio.jsx')
  assert.doesNotMatch(studio, /var\(--primary[^\n]*\n?[^\n]*color: '#fff/)
  assert.doesNotMatch(studio, /background: 'var\(--primary, #2563eb\)', color: '#ffffff'/)
  assert.match(studio, /Import Resume/)
})

// --- 4. Wording -----------------------------------------------------------------------------
test('incomplete-resume hint never repeats a whole backend sentence', () => {
  assert.equal(buildResumeIncompleteHint(['Education section cannot be empty.']), 'Add your education in My resume.')
  assert.equal(
    buildResumeIncompleteHint(['full_name', 'Education section cannot be empty.']),
    'Add your full name and education in My resume.'
  )
})

test('requirement labels are plain words', () => {
  assert.equal(requirementLabel({ is_mandatory: true, category: 'technical_skill' }), 'Required technical skill')
  assert.equal(requirementLabel({ is_mandatory: false, category: 'qualification' }), 'Preferred qualification')
})

// --- 5. Workspace close button --------------------------------------------------------------
test('Done & Return to Radar only when opened from Radar', () => {
  const modal = src('components/career/ApplicationWorkspaceModal.jsx')
  assert.match(modal, /openedFromRadar \? 'Done & Return to Radar' : 'Done'/)
  assert.match(src('components/InternshipRadar.jsx'), /openedFromRadar\s/)
  assert.doesNotMatch(src('components/career/ApplicationCenter.jsx'), /openedFromRadar/)
})

// --- 6. Banner condition and empty state ----------------------------------------------------
test('Manage in My resume banner button follows the missing graduation year only', () => {
  assert.equal(getProfileBannerInfo({ missing_fields_limiting_eligibility: ['grad_year'] }).missingGradYear, true)
  assert.equal(getProfileBannerInfo({ missing_fields_limiting_eligibility: ['academic_year'] }).missingGradYear, false)
  assert.equal(getProfileBannerInfo({ missing_fields_limiting_eligibility: [] }).show, false)
})

test('Application Center first visit shows heading, explanation and a call to action', () => {
  const center = src('components/career/ApplicationCenter.jsx')
  assert.match(center, /applications-empty-heading/)
  assert.match(center, /Find internships in the Radar/)
  assert.match(center, /Application Center\s*<\/h2>\s*<p[^>]*>\s*See where each application is/)
  assert.match(src('components/CareerCopilot.jsx'), /onNavigateToRadar=\{handleNavigateToRadar\}/)
})

test('mobile touch targets in the Application Center are at least 44px', () => {
  const css = src('index.css')
  assert.match(css, /\.application-center-root button,[\s\S]{0,80}min-height: 44px/)
})
