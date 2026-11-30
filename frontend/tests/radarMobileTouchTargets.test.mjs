import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'

const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8')

test('India Priority toggle uses the 44px mobile touch class', () => {
  const src = read('../src/components/radar/RadarFilters.jsx')
  const i = src.indexOf('onClick={onToggleIndiaOnly}')
  assert.ok(i > 0)
  assert.ok(src.slice(Math.max(0, i - 120), i + 20).includes('career-touch-btn'))
})

test('Dismiss banner button uses the 44x44 touch class', () => {
  const src = read('../src/components/InternshipRadar.jsx')
  const i = src.indexOf('aria-label="Dismiss banner"')
  assert.ok(i > 0)
  assert.ok(src.slice(Math.max(0, i - 160), i + 10).includes('career-touch-star'))
})
