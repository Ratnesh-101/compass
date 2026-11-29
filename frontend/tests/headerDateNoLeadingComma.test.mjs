import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'

const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8')

test('dashboard header has no comma before the date', () => {
  const src = read('../src/components/Dashboard.jsx')
  assert.ok(!src.includes('<span>Dashboard,</span>'))
  assert.ok(src.includes('<span>Dashboard</span>'))
})

test('timeline header date has no leading comma', () => {
  const src = read('../src/components/timeline/TimelineHeader.jsx')
  assert.ok(!src.includes('>, {today}<'))
  assert.ok(src.includes('>{today}</span>'))
})
