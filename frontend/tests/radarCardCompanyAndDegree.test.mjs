import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { cleanOpportunity } from '../src/utils/jobCardCleaner.js'
import { formatDegreeWithField, summarizeResumeImport } from '../src/utils/careerFlowText.js'

const read = p => fs.readFileSync(new URL(p, import.meta.url), 'utf8')

test('a batch label in the company field becomes a separate chip, with the programme as the company', () => {
  const cleaned = cleanOpportunity({
    company_name: 'Batch: 2027/2028',
    role_title: 'Summer Research Fellowship Programme (SRFP)',
    current_status: 'UPCOMING_CONFIRMED',
  })
  assert.equal(cleaned.company, 'SRFP')
  assert.deepEqual(cleaned.restrictions, ['Batch: 2027/2028'])
})

test('a real company name is untouched and the batch chip is not duplicated', () => {
  const cleaned = cleanOpportunity({
    company_name: 'IASc - INSA - NASI',
    role_title: 'Summer Research Fellowship Programme (SRFP)',
    requirements: { eligible_graduation_years: [2027, 2028] },
  })
  assert.equal(cleaned.company, 'IASc - INSA - NASI')
  assert.deepEqual(cleaned.restrictions, ['Batch: 2027/2028'])
})

test('degree and field are not repeated in the resume preview', () => {
  assert.equal(
    formatDegreeWithField('B.Tech in Computer Science and Engineering', 'Computer Science'),
    'B.Tech in Computer Science and Engineering',
  )
  assert.equal(formatDegreeWithField('B.Tech', 'Computer Science'), 'B.Tech in Computer Science')
  const lines = summarizeResumeImport({
    education: [{ degree: 'B.Tech in Computer Science and Engineering', field_of_study: 'Computer Science', institution: 'XYZ' }],
  })
  assert.equal(lines[0], 'B.Tech in Computer Science and Engineering, XYZ')
})

test('Export ATS Resume (Print/PDF) in the workspace modal uses the 44px touch class', () => {
  const modal = read('../src/components/career/ApplicationWorkspaceModal.jsx')
  const at = modal.indexOf('onClick={handleExportPrint}')
  assert.ok(at > 0)
  assert.match(modal.slice(at, at + 140), /career-touch-btn career-nowrap-btn/)
})
