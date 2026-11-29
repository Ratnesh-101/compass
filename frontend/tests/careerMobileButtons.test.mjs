import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'

const read = p => fs.readFileSync(new URL(p, import.meta.url), 'utf8')
const css = read('../src/index.css')
const modal = read('../src/components/career/ApplicationWorkspaceModal.jsx')
const studio = read('../src/components/career/ResumeStudio.jsx')

function classNear(src, anchor) {
  const at = src.indexOf(anchor)
  assert.ok(at > 0, anchor)
  return src.slice(at, at + 140)
}

test('<=480px: nowrap buttons keep their text on one line and never shrink', () => {
  const block = css.slice(css.indexOf('@media (max-width: 480px) {\n  .career-touch-btn'))
  assert.match(block, /\.career-nowrap-btn \{[^}]*min-width: max-content;[^}]*flex-shrink: 0/)
  assert.match(css, /\.career-nowrap-btn \{\s*white-space: nowrap/)
})

test('Word buttons, Re-Analyze, Fix in Profile and Deep Requirement Breakdown use the touch + nowrap classes', () => {
  assert.match(classNear(studio, 'onClick={handleExportDocx}'), /career-touch-btn career-nowrap-btn/)
  assert.match(classNear(modal, 'onClick={handleExportDocx}'), /career-touch-btn career-nowrap-btn/)
  assert.match(classNear(modal, 'loadJobAnalysisData(customJobDesc)}'), /career-touch-btn career-nowrap-btn/)
  assert.match(classNear(modal, "setActiveTab('job_analysis')}"), /career-touch-btn career-nowrap-btn/)
  const fix = modal.lastIndexOf('onClick={handleFixInProfile}')
  assert.match(modal.slice(fix, fix + 140), /career-touch-btn career-nowrap-btn/)
})

test('rows holding those buttons are allowed to wrap', () => {
  assert.match(modal, /flexWrap: 'wrap', gap: '8px', justifyContent: 'space-between', alignItems: 'center' \}\}>\s*<span>Match is checked/)
  assert.match(modal, /flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '12px' \}\}>/)
})
