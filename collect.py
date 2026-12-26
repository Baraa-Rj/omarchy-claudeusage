#!/usr/bin/env python3
"""Summarises local Claude Code transcripts for the baraa.claudeusage widget.

Reads ~/.claude/projects/**/*.jsonl (never writes there, never uses the
network), keeps what it needs in a small SQLite database, and prints one JSON
object. Transcripts are append-only, so each run reads only what was added.

Claude Code deletes old transcripts, so every finished week is also written
once as a Markdown report under <state>/reports/.
"""
import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

READS = 2                 # raise it when reading starts to keep something new
KEEP_DAYS = 35            # how long single replies stay in the database
TITLE_LENGTH = 100
LONG_CONTEXT = 150_000    # tokens in one request that count as a long chat
CACHE_TTL = 3600          # seconds after which Claude's prompt cache is gone
REBUILD_TOKENS = 50_000   # a cache write this big after a pause is a rebuild
MACHINE_PROMPTS = ("<task-notification>", "<local-command-", "[Request interrupted")
MACHINE_SOURCES = ("system", "task-notification", "peer")

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, ino INT, size INT, mtime INT, offset INT, tail TEXT);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, title TEXT, custom TEXT, prompt TEXT, cwd TEXT, account TEXT);
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, email TEXT);
CREATE TABLE IF NOT EXISTS replies(key TEXT PRIMARY KEY, ts REAL, session TEXT, side INT, model TEXT,
  input INT, output INT, read INT, write INT, account TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS prompts(id TEXT PRIMARY KEY, uuid TEXT, ts REAL, session TEXT, text TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS skills(id TEXT PRIMARY KEY, ts REAL, name TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS interrupts(id TEXT PRIMARY KEY, ts REAL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS tools(id TEXT PRIMARY KEY, ts REAL, name TEXT, error INT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS reports(week TEXT PRIMARY KEY);
CREATE INDEX IF NOT EXISTS replies_ts ON replies(ts);
CREATE INDEX IF NOT EXISTS prompts_ts ON prompts(ts);
CREATE INDEX IF NOT EXISTS prompts_uuid ON prompts(uuid);
CREATE INDEX IF NOT EXISTS tools_ts ON tools(ts);
"""


def one_line(text, limit=TITLE_LENGTH):
    text = " ".join("".join(c if c.isprintable() else " " for c in str(text)[:2000]).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10**12 else 0


def moment(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def identity(ts, text):
    """Forking or resuming a chat copies its messages under new uuids, but
    keeps their time, so the time and the words say which are the same."""
    return hashlib.sha1(f"{ts}:{text[:300]}".encode("utf-8", "replace")).hexdigest()


def user_text(message):
    """The text of a user message, or None when it is a tool's result."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    blocks = [b for b in content if isinstance(b, dict)]
    if not blocks or any(b.get("type") == "tool_result" for b in blocks):
        return None
    return next((str(b.get("text") or "") for b in blocks if b.get("type") == "text"), "")


# ------------------------------------------------------------------ reading

def set_session(db, session, field, value):
    db.execute(f"INSERT INTO sessions(id, {field}) VALUES(?, ?) "
               f"ON CONFLICT(id) DO UPDATE SET {field} = excluded.{field}", (session, value))


def add_prompt(db, line, session, ts, text):
    db.execute("INSERT OR IGNORE INTO prompts VALUES(?, ?, ?, ?, ?)",
               (identity(ts, text), str(line.get("uuid") or ""), ts, session, one_line(text, 300)))


def read_line(db, line, since, known):
    kind = line.get("type")
    session = str(line.get("sessionId") or "")
    if not session:
        return
    if kind == "ai-title":
        set_session(db, session, "title", one_line(line.get("aiTitle") or ""))
        return
    if kind == "custom-title":
        set_session(db, session, "custom", one_line(line.get("customTitle") or ""))
        return

    if kind == "session-owner":
        # Which Claude account the chat runs on, from here on.
        account = str(line.get("accountUuid") or "")
        if re.fullmatch(r"[0-9a-fA-F-]{36}", account):
            set_session(db, session, "account", account)
            known["owner"] = account
        return

    ts = moment(line.get("timestamp"))
    if ts is None or ts < since:
        return
    if session not in known and line.get("cwd") and not line.get("isSidechain"):
        known[session] = True
        db.execute("INSERT INTO sessions(id, cwd) VALUES(?, ?) ON CONFLICT(id) DO UPDATE "
                   "SET cwd = COALESCE(cwd, excluded.cwd)", (session, str(line["cwd"])[:500]))
    message = line.get("message") if isinstance(line.get("message"), dict) else {}

    if kind == "assistant":
        read_reply(db, line, message, session, ts, known.get("owner"))
        return

    content = message.get("content")
    if kind == "user" and isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error") is True:
                db.execute("UPDATE tools SET error = 1 WHERE id = ?", (str(block.get("tool_use_id")),))

    if line.get("isMeta") or line.get("isSidechain") or line.get("isCompactSummary"):
        return
    if kind == "attachment":
        # A prompt typed while Claude was still working.
        queued = line.get("attachment")
        if not isinstance(queued, dict) or queued.get("type") != "queued_command" \
                or queued.get("commandMode") != "prompt" or queued.get("isMeta"):
            return
        origin = queued.get("origin")
        if isinstance(origin, dict) and origin.get("kind") in MACHINE_SOURCES:
            return
        text = queued.get("prompt")
        add_prompt(db, line, session, ts, text if isinstance(text, str) else "")
        return
    if kind != "user" or line.get("promptSource") in MACHINE_SOURCES:
        return
    text = user_text(message)
    if text is None:
        return
    text = text.lstrip()
    if text.startswith("[Request interrupted"):
        db.execute("INSERT OR IGNORE INTO interrupts VALUES(?, ?)", (identity(ts, text), ts))
    elif text.startswith("<local-command-"):
        # /model, /clear and the like never reach the model: not a prompt.
        db.execute("DELETE FROM prompts WHERE uuid = ?", (str(line.get("parentUuid")),))
    elif not text.startswith(MACHINE_PROMPTS):
        add_prompt(db, line, session, ts, text)
        command = re.search(r"<command-name>/?([\w:.-]{1,80})", text[:2000])
        if command:
            db.execute("INSERT OR IGNORE INTO skills VALUES(?, ?, ?)", (identity(ts, text), ts, command.group(1)))
        if text and not text.startswith("<"):
            db.execute("INSERT INTO sessions(id, prompt) VALUES(?, ?) ON CONFLICT(id) DO UPDATE "
                       "SET prompt = COALESCE(prompt, excluded.prompt)", (session, one_line(text)))


def used_by(tool, asked):
    """The skill a tool call uses, "agent:<name>" for an agent it starts, or
    "". An agent without the Skill tool reads the skill's file instead."""
    if tool == "Skill":
        return one_line(asked.get("skill") or "", 80).lstrip("/")
    if tool in ("Agent", "Task"):
        return "agent:" + one_line(asked.get("subagent_type") or "general-purpose", 60)
    if tool == "Read":
        found = re.search(r"/skills/([^/]{1,80})/SKILL\.md$", str(asked.get("file_path") or ""))
        return one_line(found.group(1), 80) if found else ""
    return ""


def read_reply(db, line, message, session, ts, owner):
    for block in message.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id"):
            db.execute("INSERT OR IGNORE INTO tools VALUES(?, ?, ?, 0)",
                       (str(block["id"]), ts, one_line(block.get("name") or "?", 60)))
            asked = block.get("input")
            used = used_by(block.get("name"), asked) if isinstance(asked, dict) else ""
            if used:
                db.execute("INSERT OR IGNORE INTO skills VALUES(?, ?, ?)", (str(block["id"]), ts, used))
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return
    tokens = [count(usage.get(k)) for k in
              ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
    if not sum(tokens):
        return
    # One reply is written as several lines, and copied when a chat is forked
    # or resumed. The line with the most output holds the final counts.
    key = f"{message.get('id') or line.get('uuid')}:{line.get('requestId') or ''}"
    db.execute("INSERT INTO replies VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
               "model = excluded.model, input = excluded.input, output = excluded.output, "
               "read = excluded.read, write = excluded.write WHERE excluded.output >= output",
               (key, ts, session, int(line.get("isSidechain") is True),
                one_line(message.get("model") or "?", 60), *tokens, owner))


def wanted(raw):
    """A cheap look at a raw line, so big tool outputs are not parsed. Quotes
    inside a JSON string are escaped, so these match only real keys."""
    if b'"type":"assistant"' in raw or b'"ai-title"' in raw or b'"custom-title"' in raw or b'"queued_command"' in raw \
            or b'"type":"session-owner"' in raw:
        return True
    if b'"type":"user"' in raw:
        return b'"type":"tool_result"' not in raw or b'"is_error":true' in raw
    return False


def tail_of(handle, offset):
    start = max(0, offset - 256)
    handle.seek(start)
    return hashlib.sha1(handle.read(offset - start)).hexdigest()


def read_file(db, path, info, held, since):
    offset = 0
    with open(path, "rb") as handle:
        if held and held[0] == info.st_ino and info.st_size >= held[3] and tail_of(handle, held[3]) == held[4]:
            offset = held[3]
        handle.seek(offset)
        known = {}  # chats whose folder is noted, and the account in use
        for raw in handle:
            if not raw.endswith(b"\n"):
                break  # still being written; next run reads it whole
            offset += len(raw)
            if not wanted(raw):
                continue
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if isinstance(line, dict):
                read_line(db, line, since, known)
        tail = tail_of(handle, offset)
    db.execute("INSERT OR REPLACE INTO files VALUES(?, ?, ?, ?, ?, ?)",
               (str(path), info.st_ino, info.st_size, info.st_mtime_ns, offset, tail))


def scan(db, projects, since):
    held = {row[0]: row[1:] for row in db.execute("SELECT path, ino, size, mtime, offset, tail FROM files")}
    seen = set()
    for path in projects.rglob("*.jsonl"):
        try:
            info = path.stat()
            if info.st_mtime < since:
                continue
            seen.add(str(path))
            entry = held.get(str(path))
            if entry and entry[1] == info.st_size and entry[2] == info.st_mtime_ns:
                continue
            read_file(db, path, info, entry, since)
            db.commit()  # an interrupted first run carries on where it stopped
        except OSError:
            continue
    db.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in held if p not in seen])
    for table in ("replies", "prompts", "interrupts", "tools", "skills"):
        db.execute(f"DELETE FROM {table} WHERE ts < ?", (since,))
    # A chat's title, folder and first prompt go with the last of its messages.
    db.execute("DELETE FROM sessions WHERE id NOT IN (SELECT session FROM replies) "
               "AND id NOT IN (SELECT session FROM prompts)")
    db.commit()


# --------------------------------------------------------------- summarising

def totals(db, start, end):
    fresh, output, cached = db.execute(
        "SELECT COALESCE(SUM(input + output + write), 0), COALESCE(SUM(output), 0), COALESCE(SUM(read), 0) "
        "FROM replies WHERE ts >= ? AND ts < ?", (start, end)).fetchone()
    return {"fresh": fresh, "output": output, "cached": cached}


def tasks(db, start, end, limit):
    """What the chats were about, biggest first. Forks of a chat keep its
    title with "(fork)" added, and count as the same task."""
    rows = db.execute(
        "SELECT SUM(r.input + r.output + r.write), s.custom, s.title, s.prompt, s.cwd, "
        "(SELECT COUNT(*) FROM prompts p WHERE p.session = r.session AND p.ts >= ? AND p.ts < ?) "
        "FROM replies r LEFT JOIN sessions s ON s.id = r.session "
        "WHERE r.ts >= ? AND r.ts < ? GROUP BY r.session", (start, end, start, end))
    found = {}
    for fresh, custom, title, prompt, cwd, prompts in rows:
        name = re.sub(r"(\s*\(fork\))+$", "", custom or title or prompt or "")
        project = one_line(os.path.basename((cwd or "").rstrip("/")), 40)
        task = found.setdefault((name, project), {"title": name, "project": project, "fresh": 0, "prompts": 0})
        task["fresh"] += fresh
        task["prompts"] += prompts
    return sorted(found.values(), key=lambda t: -t["fresh"])[:limit]


def tips(db, start, end):
    """What the numbers suggest doing differently, most useful first. Each is
    an id for the i18n catalog and the values that fill its placeholders."""
    found = []
    span = (start, end)
    everything, long, side, output, big_output = db.execute(
        "SELECT COALESCE(SUM(input + output + read + write), 0), "
        "COALESCE(SUM(CASE WHEN side = 0 AND input + read + write > ? THEN input + output + read + write END), 0), "
        "COALESCE(SUM(CASE WHEN side = 1 THEN input + output + read + write END), 0), COALESCE(SUM(output), 0), "
        "COALESCE(SUM(CASE WHEN model LIKE '%opus%' OR model LIKE '%fable%' THEN output END), 0) "
        "FROM replies WHERE ts >= ? AND ts < ?", (LONG_CONTEXT, *span)).fetchone()
    if not everything:
        return found

    if long / everything >= 0.25:
        found.append(["longChats", {"percent": 100 * long / everything}, {"tokens": LONG_CONTEXT}])

    rebuilds = rebuilt = 0
    last_session, last_ts = None, 0
    for session, ts, write in db.execute("SELECT session, ts, write FROM replies WHERE side = 0 AND ts >= ? AND ts < ? "
                                         "ORDER BY session, ts", span):
        if session == last_session and ts - last_ts > CACHE_TTL and write >= REBUILD_TOKENS:
            rebuilds += 1
            rebuilt += write
        last_session, last_ts = session, ts
    if rebuilds >= 3:
        found.append(["coldResume", {"count": rebuilds}, {"tokens": rebuilt}])

    if output and big_output / output >= 0.8:
        found.append(["bigModel", {"percent": 100 * big_output / output}])
    if side / everything >= 0.4:
        found.append(["subagents", {"percent": 100 * side / everything}])

    calls, errors = db.execute("SELECT COUNT(*), COALESCE(SUM(error), 0) FROM tools WHERE ts >= ? AND ts < ?", span).fetchone()
    if calls >= 50 and errors / calls >= 0.05:
        name, failed = db.execute("SELECT name, SUM(error) e FROM tools WHERE ts >= ? AND ts < ? "
                                  "GROUP BY name ORDER BY e DESC LIMIT 1", span).fetchone()
        found.append(["toolErrors", {"percent": 100 * errors / calls}, {"text": name}, {"count": failed}])

    stops = db.execute("SELECT COUNT(*) FROM interrupts WHERE ts >= ? AND ts < ?", span).fetchone()[0]
    if stops >= 5:
        found.append(["interrupts", {"count": stops}])
    return [{"id": t[0], "values": t[1:]} for t in found]


# The person's own skill that helps with a tip, when they have one by this name.
TIP_SKILLS = {"bigModel": "how-we-work", "interrupts": "how-we-work", "toolErrors": "correct"}


def add_skills(tips, own):
    for tip in tips:
        skill = TIP_SKILLS.get(tip["id"], "")
        tip["skill"] = skill if skill in own else ""


def summary(db, start, end, before, before_end, days=0, limit=5):
    """One period, beside the stretch it is compared with. `start` and
    `before` are local datetimes; `days` asks for that many daily totals."""
    a, b = start.timestamp(), end.timestamp()
    out = totals(db, a, b)
    # Nothing to compare with when the record starts partway through it.
    oldest = db.execute("SELECT MIN(ts) FROM replies").fetchone()[0] or 0
    covered = oldest < (before + timedelta(days=1)).timestamp()
    out["before"] = totals(db, before.timestamp(), before_end.timestamp())["fresh"] if covered else 0
    out["prompts"] = db.execute("SELECT COUNT(*) FROM prompts WHERE ts >= ? AND ts < ?", (a, b)).fetchone()[0]
    out["sessions"] = db.execute("SELECT COUNT(DISTINCT session) FROM replies WHERE ts >= ? AND ts < ?", (a, b)).fetchone()[0]
    out["models"] = [{"name": n, "fresh": f} for n, f in db.execute(
        "SELECT model, SUM(input + output + write) f FROM replies WHERE ts >= ? AND ts < ? "
        "GROUP BY model ORDER BY f DESC LIMIT 4", (a, b))]
    out["accounts"] = [{"id": i, "fresh": f} for i, f in db.execute(
        "SELECT COALESCE(r.account, s.account) a, SUM(input + output + write) FROM replies r "
        "LEFT JOIN sessions s ON s.id = r.session WHERE r.ts >= ? AND r.ts < ? AND a IS NOT NULL GROUP BY a", (a, b))]
    out["days"] = [{"date": (start + timedelta(days=i)).strftime("%Y-%m-%d"),
                    "fresh": totals(db, (start + timedelta(days=i)).timestamp(),
                                    (start + timedelta(days=i + 1)).timestamp())["fresh"]} for i in range(days)]
    out["tasks"] = tasks(db, a, b, limit)
    out["tips"] = tips(db, a, b)
    return out


# -------------------------------------------------------------------- skills

IDEA_DAYS = 14
REPEATED = 5              # times, on REPEATED_DAYS days, that make a habit
REPEATED_DAYS = 3
NOT_VERBS = set("""yes yeah yep yup ok okay no nope sure continue thank thanks hi hello hey i it its this that these those the
a an we he she they u you your ur my our did do does is are was were am has have had what how why when where who which so but if
not all any good great nice perfect done still there here""".split())
STOP = set("""a about after again all also always am an and any anything are as at be because been before being best but by
can check continue could did didn do does doesn doing don done each else every everything first for from get give go going
good got great had has have hello help her here hey him his how i if in into is it its just keep know let lets like ll look
make many maybe me meanwhile more my need new next no not now ok okay of on one only or other our out over please re really
run same say see send should show so some something start still sure take tell thank thanks that the their them then there
these they thing things think this those to too two up us use ve very want was way we well were what when where which while
who why will with work would yeah yep yes yet you your ur pls plz file files code claude skill skills user task tasks
using used find another today both using uses any before when whenever asks ask session chat""".split())


def words(text):
    found = re.findall(r"[^\W\d_]{3,}", text.lower())
    return {stem(w) for w in found if w not in STOP}


def read_skill(path):
    """(name, description) from a SKILL.md, None when it has neither."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            head = handle.read(6000)
    except OSError:
        return None
    parts = head.split("---", 2)
    if len(parts) < 3 or parts[0].strip():
        return None
    field = lambda key: re.search(rf"^{key}:[ \t]*(?:[>|][+-]?[ \t]*\n)?((?:.*)(?:\n[ \t]+.*)*)", parts[1], re.M)
    name, about = field("name"), field("description")
    name = one_line(name.group(1).strip(" \"'"), 60) if name else Path(path).parent.name
    return (name, one_line(about.group(1).strip(" \"'"), 1500)) if about else None


def workflow(db, folder, since):
    """The person's own skills and agents, with how often each was used. In
    `folder`: skills/<name>/SKILL.md, agents/<name>.md, and the skills of one
    project in projects/<project>/skills/."""
    uses = Counter()
    for name, n in db.execute("SELECT name, COUNT(*) FROM skills WHERE ts >= ? GROUP BY name", (since,)):
        uses[name if name.startswith("agent:") else name.split(":")[-1]] += n

    def listed(paths, prefix="", project=""):
        out = []
        for path in sorted(paths):
            found = read_skill(path)
            if found:
                # An agent file without a name field is called after itself.
                name = path.stem if found[0] == path.parent.name and prefix else found[0]
                out.append({"name": name, "about": one_line(found[1], 120), "project": project,
                            "uses": uses[prefix + name], "file": str(path)})
        return out

    skills = listed(folder.glob("skills/*/SKILL.md"))
    for path in sorted(folder.glob("projects/*/skills")):
        skills += listed(path.glob("*/SKILL.md"), project=one_line(path.parent.name, 40))
    return {"dir": str(folder), "links": (folder / "link.sh").is_file(),
            "skills": skills, "agents": listed(folder.glob("agents/*.md"), "agent:")}


def skill_catalog(claude, account, folders):
    """Skills on this machine: {name: (description, plugin)}, `plugin` naming
    what to install for one that isn't active yet and "" for one that is."""
    def read_json(path):
        try:
            data = json.loads(path.read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    found = {}

    def add(paths, prefix="", plugin=""):
        for path in sorted(paths):
            skill = read_skill(path)
            if skill:
                found.setdefault(prefix + skill[0], (skill[1], plugin))

    add((claude / "skills").glob("*/SKILL.md"))
    if account:
        add((claude / "skills/synced").glob(f"*_{account}/*/SKILL.md"), "anthropic-skills:")
    home = Path.home()
    for folder in folders:
        folder = Path(folder)
        for place in [folder, *folder.parents]:
            if place == home or home not in place.parents:
                break
            add((place / ".claude/skills").glob("*/SKILL.md"))
    enabled = read_json(claude / "settings.json").get("enabledPlugins")
    enabled = {k for k, on in enabled.items() if on} if isinstance(enabled, dict) else set()
    installed = read_json(claude / "plugins/installed_plugins.json").get("plugins")
    for key, places in (installed.items() if isinstance(installed, dict) else ()):
        if key in enabled and isinstance(places, list):
            for place in places:
                if isinstance(place, dict) and place.get("installPath"):
                    add(Path(place["installPath"]).glob("**/skills/*/SKILL.md"), key.split("@")[0] + ":")
    for market in (claude / "plugins/marketplaces").glob("*"):
        for path in market.glob("**/plugins/*/skills/*/SKILL.md"):
            plugin = f"{path.parents[2].name}@{market.name}"
            if plugin not in enabled:
                add([path], path.parents[2].name + ":", plugin)
    return found


def stem(word):
    return word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word


def request(text):
    """(verb, subject words) of something Claude is told to do, or None for an
    answer ("yes, post it"), a question or a remark ("i have sent it")."""
    if text.startswith(("<", "[")):
        return None
    text = re.sub(r"^(?:(?:please|pls|now|then|also|and|meanwhile|next|can (?:you|u)|could (?:you|u)|i want (?:you|u) to|"
                  r"i need (?:you|u) to|let'?s|go|just)\b[\s,]*)+", "", text.lower())
    said = re.findall(r"[^\W_]+", text)
    if not 2 <= len(said) <= 30 or said[0] in NOT_VERBS:
        return None
    return said[0], words(" ".join(said[1:]))


def habits(rows):
    """Requests made again and again, as {text, words, count}. Rows are
    (ts, text). One verb about one subject is one habit, so "check the latest
    from Ann" and "check Bob's latest" count together."""
    verbs = {}
    for ts, text in rows:
        asked = request(text)
        if asked and asked[1]:
            verbs.setdefault(asked[0], []).append((ts, text, asked[1]))
    out = []
    for verb, asked in verbs.items():
        while len(asked) >= REPEATED:
            subject, times = Counter(w for _, _, about in asked for w in about).most_common(1)[0]
            if times < REPEATED:
                break
            same = [a for a in asked if subject in a[2]]
            asked = [a for a in asked if subject not in a[2]]
            if len({datetime.fromtimestamp(ts).date() for ts, _, _ in same}) < REPEATED_DAYS:
                continue
            tally = Counter(w for _, _, about in same for w in about)
            out.append({"text": min((t for _, t, _ in same), key=len), "count": times, "verb": verb, "subject": subject,
                        "words": {w for w, n in tally.items() if n >= times * 0.3} | {subject}})
    return sorted(out, key=lambda h: -h["count"])


def spaced(name):
    return re.sub(r"[-_:.]", " ", name)


def best_skill(habit, catalog, about, own=()):
    """The skill whose description covers a habit, or None. It must share most
    of the habit's words, weighted by how rare they are, or be named after a
    subject few other skills mention. One of the person's `own` skills also
    fits when its name has the habit's verb and it mentions the subject."""
    spread = {w: sum(w in a for a in about.values()) for w in habit["words"]}
    weight = {w: math.log((1 + len(about)) / (1 + n)) + 0.1 for w, n in spread.items()}
    fits = []
    for name, known in about.items():
        shared = habit["words"] & known
        fit = sum(weight[w] for w in shared) / sum(weight.values())
        named = habit["subject"] in words(spaced(name)) and spread[habit["subject"]] <= 5
        if name in own and habit["verb"] in spaced(name).split() and habit["subject"] in known:
            named = True
        if named or (fit >= 0.6 and len(shared) >= 2):
            mentions = catalog[name][0].lower().count(habit["subject"])
            fits.append((named, not catalog[name][1], round(fit, 1), name in own, mentions, name))
    return max(fits)[-1] if fits else None


def skill_ideas(db, claude, account, since, own=frozenset(), limit=3):
    """For each habit: an installed skill that covers it, or one to create.
    One of the person's `own` skills needs no suggestion, even before its
    first use: they made it for this, and Claude starts it by itself."""
    rows = db.execute("SELECT ts, text FROM prompts WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    folders = [r[0] for r in db.execute(
        "SELECT DISTINCT s.cwd FROM sessions s JOIN replies r ON r.session = s.id WHERE r.ts >= ? AND s.cwd IS NOT NULL", (since,))]
    catalog = skill_catalog(claude, account, folders)
    used = {n.split(":")[-1] for (n,) in db.execute("SELECT DISTINCT name FROM skills WHERE ts >= ?", (since,))}
    about = {name: words(spaced(name) + " " + text) for name, (text, _) in catalog.items()}
    ideas = []
    for habit in habits(rows):
        match = best_skill(habit, catalog, about, own)
        if match:
            if match.split(":")[-1] in used | own or any(i.get("skill") == match for i in ideas):
                continue
            ideas.append({"kind": "install" if catalog[match][1] else "use", "skill": match, "plugin": catalog[match][1],
                          "text": one_line(habit["text"], 80), "count": habit["count"]})
        else:
            ideas.append({"kind": "create", "skill": "", "plugin": "", "text": one_line(habit["text"], 80), "count": habit["count"]})
    return ideas[:limit]


# ------------------------------------------------------------------ accounts

def signed_in(config):
    """(account id, email) Claude Code is signed in with now."""
    try:
        account = json.loads(config.read_text("utf-8")).get("oauthAccount") or {}
        return str(account.get("accountUuid") or ""), one_line(account.get("emailAddress") or "", 80)
    except (OSError, ValueError, AttributeError):
        return "", ""


def limits(cache, account, now):
    """Percent used of the 5-hour and weekly limits, as Omarchy last read them
    for this account; -1 for unknown, 0 once the window has started over."""
    out = {"session": -1, "weekly": -1}
    try:
        entries = json.loads((cache / f"claude-limits-{account}.json").read_text("utf-8"))["limits"]
        for entry in entries:
            key = {"Session": "session", "Weekly": "weekly"}.get(str(entry["label"]).split(" ")[0])
            if key and out[key] < 0:
                resets = moment(entry.get("resetsAt"))
                percent = max(0, min(100, 100 * float(entry["percent"])))
                out[key] = 0 if resets and resets <= now else percent
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out


def accounts(db, cache, current, now):
    """Every account seen in the transcripts, the one in use first."""
    ids = [r[0] for r in db.execute(
        "SELECT COALESCE(r.account, s.account) a FROM replies r LEFT JOIN sessions s ON s.id = r.session "
        "WHERE a IS NOT NULL GROUP BY a ORDER BY MAX(r.ts) DESC LIMIT 6")]
    if current:
        ids = [current] + [i for i in ids if i != current]
    emails = dict(db.execute("SELECT id, email FROM accounts"))
    # An email is known only once its account has been the one signed in.
    return [{"id": i, "name": emails.get(i, "").split("@")[0], "short": i[:4], "current": i == current,
             **limits(cache, i, now)} for i in ids]


def switch_to(people):
    """The id of an account with room, when the one in use is nearly full."""
    full = lambda a: max(a["session"], a["weekly"])
    here = next((a for a in people if a["current"]), None)
    if not here or full(here) < 80:
        return ""
    room = [a for a in people if not a["current"] and 0 <= full(a) < 60]
    return min(room, key=full)["id"] if room else ""


# ------------------------------------------------------------------- reports

def compact(n):
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= size:
            return f"{n / size:.1f}{unit}"
    return str(int(n))


def translations(directory, language):
    strings = {}
    for name in ("en", language.split("-")[0], language):
        try:
            strings.update(json.loads((directory / f"{name}.json").read_text("utf-8")))
        except (OSError, ValueError):
            continue
    return strings


def fill(strings, key, values):
    text = strings.get(key, key)
    for i, value in enumerate(values, 1):
        (kind, v), = value.items()
        shown = compact(v) if kind == "tokens" else str(round(v)) if kind in ("percent", "count") else markdown(v)
        text = text.replace(f"%{i}", shown)
    return text


def markdown(text):
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", text)


def write_report(path, start, data, people, ideas, strings):
    t = lambda key, *values: fill(strings, key, values)
    end = start + timedelta(days=6)
    change = "" if not data["before"] else f" ({100 * (data['fresh'] - data['before']) / data['before']:+.0f}%)"
    lines = [f"# {t('title')}: {start:%Y-%m-%d} – {end:%Y-%m-%d}", "",
             f"- {t('fresh')}: {compact(data['fresh'])}{change}", f"- {t('cached')}: {compact(data['cached'])}",
             f"- {t('prompts')}: {data['prompts']}", f"- {t('sessions')}: {data['sessions']}", "",
             f"## {t('tips')}", ""]
    lines += [f"- {t('tip.' + tip['id'], *tip['values'])}" for tip in data["tips"]] or [f"- {t('noTips')}"]
    lines += ["", f"## {t('tasks')}", ""]
    lines += [f"- {markdown(k['title'] or t('untitled'))} ({markdown(k['project'])}): {compact(k['fresh'])}" for k in data["tasks"]]
    lines += ["", f"## {t('models')}", ""] + [f"- {markdown(m['name'])}: {compact(m['fresh'])}" for m in data["models"]]
    lines += ["", f"## {t('days')}", ""] + [f"- {d['date']}: {compact(d['fresh'])}" for d in data["days"]]
    names = {p["id"]: p["name"] or t("account", {"text": p["short"]}) for p in people}
    lines += ["", f"## {t('accounts')}", ""]
    lines += [f"- {markdown(names.get(a['id'], a['id'][:4]))}: {compact(a['fresh'])}" for a in data["accounts"]]
    if ideas:
        lines += ["", f"## {t('skills')}", ""]
        lines += [f"- {t('skill.' + i['kind'], {'text': i['text']}, {'count': i['count']}, {'text': i['skill']}, {'text': i['plugin']})}"
                  for i in ideas]
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    partial.write_text("\n".join(lines) + "\n", "utf-8")
    partial.replace(path)


# ---------------------------------------------------------------------- main

def collect(claude, state, cache, config, week_start=0, language="en", now=None, folder=None):
    now = now or datetime.now()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(state / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one bar per monitor, one scan at a time
        db = sqlite3.connect(state / "usage.db")
        db.executescript(SCHEMA)
        os.chmod(state / "usage.db", 0o600)
        if db.execute("PRAGMA user_version").fetchone()[0] < READS:
            # Read every transcript again; what is already kept is not counted twice.
            db.execute("DELETE FROM files")
            db.execute(f"PRAGMA user_version = {READS}")
            db.commit()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week = today - timedelta(days=(today.weekday() + 1 - week_start) % 7)
        day, seven = timedelta(days=1), timedelta(days=7)
        since = today - timedelta(days=KEEP_DAYS)
        scan(db, claude / "projects", since.timestamp())
        current, email = signed_in(config)
        if current and email:
            db.execute("INSERT OR REPLACE INTO accounts VALUES(?, ?)", (current, email))
        people = accounts(db, cache, current, now.timestamp())
        recent = (today - timedelta(days=IDEA_DAYS)).timestamp()
        flow = workflow(db, folder or claude, recent)
        own = {s["name"] for s in flow["skills"] if not s["project"]}
        ideas = skill_ideas(db, claude, current, recent, {s["name"] for s in flow["skills"]})

        # Every finished week still wholly on record gets its report, once.
        reports = state / "reports"
        first_run = db.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0
        strings = translations(Path(__file__).resolve().parent / "i18n", language)
        new_report = False
        start = week - seven
        oldest = db.execute("SELECT MIN(ts) FROM replies").fetchone()[0] or 0
        while start >= since and (start + day).timestamp() > oldest:
            name = f"{start:%Y-%m-%d}"
            if not db.execute("SELECT 1 FROM reports WHERE week = ?", (name,)).fetchone():
                data = summary(db, start, start + seven, start - seven, start, 7, 25)
                if data["fresh"]:
                    # Skill ideas come from the last days, so only the latest week gets them.
                    write_report(reports / f"{name}.md", start, data, people, ideas if start == week - seven else [], strings)
                    db.execute("INSERT INTO reports VALUES(?)", (name,))
                    new_report = new_report or (start == week - seven and not first_run)
            start -= seven
        db.commit()

        last_report = reports / f"{week - seven:%Y-%m-%d}.md"
        result = {
            "today": summary(db, today, now, today - day, now - day),
            "week": summary(db, week, now, week - seven, now - seven, 7),
            "lastWeek": summary(db, week - seven, week, week - seven - seven, week - seven, 7),
            "accounts": people,
            "switchTo": switch_to(people),
            "skills": ideas,
            "workflow": flow,
            "report": str(last_report) if last_report.exists() else "",
            "newReport": new_report,
        }
        for period in ("today", "week", "lastWeek"):
            add_skills(result[period]["tips"], own)
        db.close()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--week-start", type=int, default=0, choices=range(7), help="0 is Sunday")
    parser.add_argument("--lang", default="en")
    parser.add_argument("--workflow", default="", help="folder with your own skills/ and agents/ (default: Claude Code's)")
    args = parser.parse_args()
    home = Path.home()
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    claude = Path(override) if override else home / ".claude"
    config = claude / ".claude.json" if override else home / ".claude.json"
    state = Path(os.environ.get("XDG_STATE_HOME") or home / ".local/state") / "omarchy/baraa.claudeusage"
    cache = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache") / "omarchy/agent-usage"
    language = args.lang if re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z]{2,4})?", args.lang) else "en"
    json.dump(collect(claude, state, cache, config, args.week_start, language,
                      folder=Path(args.workflow).expanduser() if args.workflow else None), sys.stdout)


if __name__ == "__main__":
    main()
