import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { sectionFromText, blockedSection, blockedWorkspaceSection } from '../src/utils/applicationStages.js'
import { contentToSections, buildSectionsContent } from '../src/components/career/resumeEditorModel.js'

const srcDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src')
const read = (rel) => fs.readFileSync(path.join(srcDir, rel), 'utf8')

test('D: the blocked section is found in free text and in missing_fields', () => {
  assert.equal(sectionFromText('add your education in My resume'), 'education')
  assert.equal(sectionFromText('add your name'), null)
  assert.equal(blockedSection({ status: 'NEEDS_INFORMATION', missing_fields: ['Education details'] }), 'education')
  // a 422 on prepare has no application yet: the section comes from the error text
  assert.equal(blockedWorkspaceSection(null, 'preparing', null, 'Add your education in My resume, then try again.'), 'education')
})

test('D: Fix in Profile opens My resume at the blocked section', () => {
  const code = read('components/career/ApplicationWorkspaceModal.jsx')
  const fn = code.match(/const handleFixInProfile = \(\) => \{[\s\S]*?\r?\n  \}\r?\n/)
  assert.ok(fn, 'handleFixInProfile must exist')
  assert.match(fn[0], /blockedWorkspaceSection\(application, appStatus, resume, error\)/)
  assert.match(fn[0], /onNavigateToResumeStudio\(section \|\| undefined\)/)
})

test('J: the expected 422 is not logged and the status chip does not say Preparing', () => {
  const code = read('components/career/ApplicationWorkspaceModal.jsx')
  assert.match(code, /if \(err\.status !== 422\) console\.error\('Error loading application workspace:'/)
  assert.match(code, /Status: \{needsProfile \? 'Needs your details' : formatStatusLabel\(appStatus\)\}/)
})

function luminance(hex) {
  const n = parseInt(hex.replace('#', ''), 16)
  const ch = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => {
    const s = v / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
}
const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

test('E: the active tab text is at least 4.5:1 on the hover surface in light mode', () => {
  const css = read('index.css')
  const light = css.match(/:root, :root\[data-theme="light"\] \{[\s\S]*?\n\}/)[0]
  const text = light.match(/--tab-active-text:\s*(#[0-9a-fA-F]{6})/)
  assert.ok(text, 'light mode sets a literal --tab-active-text colour')
  const soft = light.match(/--bg-card-soft:\s*(#[0-9a-fA-F]{6})/)[1]
  assert.ok(contrast(text[1], soft) >= 4.5, `contrast ${contrast(text[1], soft).toFixed(2)}`)
  assert.ok(contrast(text[1], '#ffffff') >= 4.5)
})

test('G: Save Profile and Cancel are at least 44px tall', () => {
  const code = read('components/radar/RadarProfileModal.jsx')
  const buttons = code.match(/<button\s+type="submit"[\s\S]*?<\/button>/)[0]
  assert.match(buttons, /minHeight: '44px'/)
  assert.ok((code.match(/minHeight: '44px'/g) || []).length >= 2)
})

test('H: internships appear under Experience in the editor and are not saved twice', () => {
  const content = {
    experience: [{ company: 'Acme', role_title: 'Engineer', start_date: '2024', end_date: '2025', highlights: [] }],
    internships: [{ company: 'Zorvanthique Quantum Robotics Pvt Ltd', role_title: 'Software Intern', start_date: 'May 2025', end_date: 'Jul 2025', highlights: [] }],
  }
  const sections = contentToSections(content)
  assert.deepEqual(sections.experience.map((x) => x.company), ['Acme', 'Zorvanthique Quantum Robotics Pvt Ltd'])
  const built = buildSectionsContent(sections, content)
  assert.equal(built.ok, true)
  assert.equal(built.content.experience.length, 2)
  assert.deepEqual(built.content.internships, [])
})
