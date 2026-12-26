// Run with: node --test ~/.config/omarchy/plugins/baraa.claudeusage/tests/
const test = require("node:test")
const assert = require("node:assert/strict")
const fs = require("node:fs")
const path = require("node:path")
const vm = require("node:vm")

// Model.js is a QML library: drop the pragma and evaluate it as a script.
const read = name => fs.readFileSync(path.join(__dirname, "..", name), "utf8")
const Model = {}
vm.runInNewContext(read("Model.js").replace(/^\.pragma library\s*$/m, ""), Model)
const plain = value => JSON.parse(JSON.stringify(value))

test("token counts are shortened", () => {
  assert.deepEqual(plain(Model.compact(950)), { value: 950, decimals: 0, unit: "" })
  assert.deepEqual(plain(Model.compact(1500)), { value: 1.5, decimals: 1, unit: "thousand" })
  assert.equal(Model.compact(999999).unit, "million")
  assert.deepEqual(plain(Model.compact(40.3e6)), { value: 40.3, decimals: 1, unit: "million" })
  assert.equal(Model.compact(NaN).value, 0)
})

test("a period is compared only with one that has data", () => {
  assert.equal(Model.change(100, 0), null)
  assert.deepEqual(plain(Model.change(150, 100)), { key: "more", percent: 50 })
  assert.deepEqual(plain(Model.change(50, 100)), { key: "less", percent: 50 })
  assert.equal(Model.change(102, 100).key, "same")
})

test("model ids read as names", () => {
  assert.equal(Model.modelName("claude-opus-5-6"), "Opus 5.6")
  assert.equal(Model.modelName("claude-haiku-4-5-20251001"), "Haiku 4.5")
  assert.equal(Model.modelName("something-else"), "something-else")
})

test("bad collector output is refused and long lists are cut", () => {
  assert.equal(Model.parse(""), null)
  assert.equal(Model.parse("{}"), null)
  const period = { fresh: 1, tasks: Array(50).fill({}), tips: "no" }
  const usage = Model.parse(JSON.stringify({ today: period, week: period, lastWeek: period }))
  assert.equal(usage.today.tasks.length, 5)
  assert.equal(usage.today.tips.length, 0)
  assert.equal(usage.newReport, false)
})

test("suggested skills become the command to paste", () => {
  assert.equal(Model.command({ kind: "use", skill: "a:b" }), "/a:b")
  assert.equal(Model.command({ kind: "install", plugin: "p@m" }), "/plugin install p@m")
})

test("new skills go to the workflow's folder", () => {
  const idea = { kind: "create", text: "check it", count: 5 }
  assert.match(Model.createPrompt(idea, { dir: "/w", links: false }), /\/w\/skills\/<name>\/SKILL\.md\.$/)
  assert.match(Model.createPrompt(idea, { dir: "/w", links: true }), /\/w\/link\.sh/)
  assert.deepEqual(plain(Model.projects([{ project: "" }, { project: "a" }, { project: "a" }])), ["a"])
})

test("no text in the widget can be read as markup", () => {
  const qml = read("BarWidget.qml")
  // Every text on the card is a Label, and Label is plain text.
  assert.match(qml, /component Label: Text \{\s*textFormat: Text\.PlainText/)
  assert.equal((qml.match(/(^|\s)Text \{/g) || []).length, 1)
  // The tooltip and buttons, whose format isn't ours to set, get fixed strings only.
  assert.match(qml, /tooltipText: strings\.t\("tooltip"\)/)
})

test("translations have the same keys and placeholders as English", () => {
  const en = JSON.parse(read("i18n/en.json"))
  for (const file of fs.readdirSync(path.join(__dirname, "../i18n"))) {
    const other = JSON.parse(read("i18n/" + file))
    assert.deepEqual(Object.keys(other).sort(), Object.keys(en).sort(), file)
    for (const key in en) {
      const holes = text => (text.match(/%\d/g) || []).sort().join()
      assert.equal(holes(other[key]), holes(en[key]), file + " " + key)
    }
  }
})
