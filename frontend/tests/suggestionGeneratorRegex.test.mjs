import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'

test('suggestionGenerator has no backspace characters in its regexes', () => {
  const src = fs.readFileSync(new URL('../src/utils/suggestionGenerator.js', import.meta.url), 'utf8')
  assert.equal(src.includes(String.fromCharCode(8)), false)
})
