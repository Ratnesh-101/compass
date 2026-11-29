import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'

const read = p => fs.readFileSync(new URL(p, import.meta.url), 'utf8')
const css = read('../src/index.css')

test('mobile touch class gives 44px targets at <=480px, and the star a 44x44 hit area', () => {
  const block = css.slice(css.indexOf('@media (max-width: 480px) {\n  .career-touch-btn'))
  assert.match(block, /\.career-touch-btn \{[^}]*min-height: 44px/)
  assert.match(block, /\.career-touch-star \{[^}]*min-width: 44px;[^}]*min-height: 44px/)
})

test('the listed primary buttons use the touch class', () => {
  const studio = read('../src/components/career/ResumeStudio.jsx')
  for (const anchor of ['setShowImportModal(true)}', 'setShowGitHubModal(true)}', 'setShowExternalProfileModal(true)}', 'onClick={handleRunValidation}']) {
    const at = studio.indexOf(anchor)
    assert.ok(at > 0, anchor)
    assert.match(studio.slice(at, at + 120), /className="career-touch-btn"/, anchor)
  }
  const save = studio.indexOf('type="submit"')
  assert.match(studio.slice(save, save + 80), /career-touch-btn/)
  assert.match(read('../src/components/career/ResumeEditorSections.jsx'), /onClick=\{onAdd\} className="career-touch-btn"/)
  assert.match(read('../src/components/career/TopMatchesBar.jsx'), /className="career-touch-btn"/)
  assert.equal((read('../src/components/career/JobLinkInput.jsx').match(/career-touch-btn/g) || []).length, 2)
  assert.match(read('../src/components/radar/RadarOpportunityCard.jsx'), /className="career-touch-star"/)
})

test('Print / PDF does not wrap and its row may wrap', () => {
  const studio = read('../src/components/career/ResumeStudio.jsx')
  const at = studio.indexOf('id="btn-print-pdf"')
  assert.match(studio.slice(at, at + 200), /career-nowrap-btn/)
  assert.match(css, /\.career-nowrap-btn \{\s*white-space: nowrap;/)
  assert.match(studio, /className="career-export-row" style=\{\{[^}]*flexWrap: 'wrap'/)
})

test('no blue box-shadow left on career buttons', () => {
  for (const f of ['ResumeStudio.jsx', 'ResumeImportModal.jsx', 'ExternalProfileImportModal.jsx']) {
    assert.doesNotMatch(read(`../src/components/career/${f}`), /rgba\(37, ?99, ?235/, f)
  }
})

test('Radar keeps a "Manage in My resume" link whenever a profile exists', () => {
  const cards = read('../src/components/radar/RadarOverviewCards.jsx')
  assert.match(cards, /hasProfile && goToResumeStudio && !\(hasIncompleteProfile && banner\.missingGradYear\)/)
  assert.match(cards, /data-testid="radar-manage-resume-link"/)
})

test('single prepare surfaces the server message and offers My resume on a 422', () => {
  const api = read('../src/api/careerApi.js')
  const at = api.indexOf('export async function prepareApplication(')
  assert.match(api.slice(at, at + 400), /errorFromResponse\(res, 'Failed to prepare application'\)/)
  const modal = read('../src/components/career/ApplicationWorkspaceModal.jsx')
  assert.match(modal, /setNeedsProfile\(err\.status === 422\)/)
  assert.match(modal, /Open My resume/)
})
