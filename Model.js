.pragma library

// What collect.py printed, checked, or null when it isn't usable.
function parse(raw) {
  var data
  try { data = JSON.parse(raw) } catch (e) { return null }
  if (!data || typeof data !== "object") return null
  var out = { accounts: [], skills: [], switchTo: String(data.switchTo || ""), report: String(data.report || ""), newReport: data.newReport === true }
  var periods = ["today", "week", "lastWeek"]
  for (var i = 0; i < periods.length; i++) {
    var p = data[periods[i]]
    if (!p || typeof p !== "object") return null
    out[periods[i]] = {
      fresh: number(p.fresh), cached: number(p.cached), before: number(p.before),
      prompts: number(p.prompts), sessions: number(p.sessions),
      days: list(p.days, 7), models: list(p.models, 4), tasks: list(p.tasks, 5), tips: list(p.tips, 3), accounts: list(p.accounts, 6)
    }
  }
  out.accounts = list(data.accounts, 6)
  out.skills = list(data.skills, 3)
  return out
}

function list(value, most) { return Array.isArray(value) ? value.slice(0, most) : [] }
function number(value) { return typeof value === "number" && isFinite(value) && value > 0 ? value : 0 }

// A token count as the number to show, its decimals, and the catalog key of
// its unit ("" for none).
function compact(value) {
  var n = number(value)
  var units = [[1e9, "billion"], [1e6, "million"], [1e3, "thousand"]]
  for (var i = 0; i < units.length; i++) {
    // 999,950 rounds to 1000.0K, so it is already shown as 1.0M.
    if (n >= units[i][0] * 0.99995) {
      var v = n / units[i][0]
      return { value: v, decimals: v < 99.95 ? 1 : 0, unit: units[i][1] }
    }
  }
  return { value: Math.round(n), decimals: 0, unit: "" }
}

// How a period compares with the one before: { key, percent }, or null when
// there is nothing to compare with.
function change(now, before) {
  if (!(before > 0)) return null
  var percent = Math.round(100 * (now - before) / before)
  if (Math.abs(percent) < 5) return { key: "same", percent: 0 }
  return { key: percent > 0 ? "more" : "less", percent: Math.abs(percent) }
}

function largest(days) {
  return days.reduce(function(most, d) { return Math.max(most, number(d.fresh)) }, 1)
}

// "2026-12-26" as a local date; new Date(text) would read it as UTC.
function day(text) {
  var parts = String(text).split("-")
  return new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]))
}

function modelName(id) {
  var m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(String(id))
  return m ? m[1].charAt(0).toUpperCase() + m[1].slice(1) + " " + m[2] + (m[3] ? "." + m[3] : "") : String(id)
}

function accountTokens(period, id) {
  for (var i = 0; i < period.accounts.length; i++)
    if (period.accounts[i].id === id) return number(period.accounts[i].fresh)
  return 0
}

// What to paste into Claude Code to use a suggested skill.
function command(idea) {
  return idea.kind === "install" ? "/plugin install " + idea.plugin : "/" + idea.skill
}

function createPrompt(idea) {
  return "I keep asking you for things like this (" + idea.count + " times in two weeks): \"" + idea.text + "\". "
    + "Help me turn it into a Claude Code skill. First check whether a skill I already have covers it. "
    + "If not, ask me what a good result looks like, then write it to ~/.claude/skills/<name>/SKILL.md."
}

function ideasPrompt(report) {
  return "Read my weekly Claude Code usage report at " + report + ". Look at what I worked on and what I repeat, "
    + "and at the skills I already have. Suggest up to three skills that would save me the most work, existing ones first. "
    + "Don't create or install anything until I choose."
}
