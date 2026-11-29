import test from 'node:test'
import assert from 'node:assert/strict'
import { summarizeResumeImport } from '../src/utils/careerFlowText.js'

const edu = { degree: 'B.Tech', field_of_study: 'Computer Science and Engineering', institution: 'XYZ', start_year: 2024, end_year: 2028 }

test('preview shows the graduation month when it was parsed', () => {
  const lines = summarizeResumeImport({ education: [edu], evidence_notes: { grad_month_1: '5' } })
  assert.equal(lines[0], 'B.Tech in Computer Science and Engineering, XYZ (2024 - May 2028)')
})

test('preview keeps plain years when no month was parsed', () => {
  const lines = summarizeResumeImport({ education: [edu] })
  assert.equal(lines[0], 'B.Tech in Computer Science and Engineering, XYZ (2024-2028)')
})
