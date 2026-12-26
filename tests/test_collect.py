"""Run with: python3 -B ~/.config/omarchy/plugins/baraa.claudeusage/tests/test_collect.py"""
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect

NOW = datetime(2026, 12, 23, 12, 0)  # a Wednesday; weeks start on Sunday
A, B = "a" * 8 + "-0000-4000-8000-" + "a" * 12, "b" * 8 + "-0000-4000-8000-" + "b" * 12


class Collect(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = Path(held.name)
        (self.root / "claude/projects/p").mkdir(parents=True)
        (self.root / "cache").mkdir()

    def write(self, name, *lines, mode="a"):
        path = self.root / "claude/projects/p" / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, mode) as f:
            for line in lines:
                f.write(json.dumps({"sessionId": "s1", **line}, separators=(",", ":")) + "\n")
        return path

    def run_it(self, now=NOW, folder=None):
        return collect.collect(self.root / "claude", self.root / "state", self.root / "cache",
                               self.root / "claude.json", now=now, folder=folder)

    @staticmethod
    def at(when):
        return when.astimezone().isoformat()

    def reply(self, id, when=NOW - timedelta(hours=1), out=10, **more):
        usage = {"input_tokens": 1, "output_tokens": out, "cache_read_input_tokens": more.pop("read", 100),
                 "cache_creation_input_tokens": 5}
        return {"type": "assistant", "timestamp": self.at(when), "requestId": "r" + id, "cwd": "/x/proj",
                "message": {"id": id, "model": "claude-opus-5-6", "usage": usage, "content": more.pop("content", [])}, **more}

    def prompt(self, text, when=NOW - timedelta(hours=1), uuid="u", **more):
        return {"type": "user", "uuid": uuid, "timestamp": self.at(when), "message": {"content": text}, **more}

    def test_streamed_and_forked_copies_count_once(self):
        self.write("one", self.reply("m1", out=2), self.reply("m1", out=10), self.prompt("fix the parser", uuid="u1"))
        self.write("fork", {**self.reply("m1", out=10), "sessionId": "s2"},
                   {**self.prompt("fix the parser", uuid="u2"), "sessionId": "s2"})
        today = self.run_it()["today"]
        self.assertEqual((today["fresh"], today["cached"], today["prompts"]), (16, 100, 1))

    def test_only_typed_prompts_count(self):
        self.write("one", self.reply("m1"), self.prompt("real one", uuid="1"),
                   self.prompt("<task-notification>x", uuid="2"), self.prompt("meta", uuid="3", isMeta=True),
                   self.prompt("side", uuid="4", isSidechain=True), self.prompt("<command-name>/model</command-name>", uuid="5"),
                   self.prompt("<local-command-stdout>ok", uuid="6", parentUuid="5"),
                   self.prompt("[Request interrupted by user]", uuid="7"))
        self.assertEqual(self.run_it()["today"]["prompts"], 1)

    def test_appended_lines_are_picked_up_and_half_lines_wait(self):
        path = self.write("one", self.reply("m1"))
        self.assertEqual(self.run_it()["today"]["fresh"], 16)
        line = json.dumps({"sessionId": "s1", **self.reply("m2")}, separators=(",", ":"))
        with open(path, "a") as f:
            f.write(line[:50])
        self.assertEqual(self.run_it()["today"]["fresh"], 16)
        with open(path, "a") as f:
            f.write(line[50:] + "\n")
        self.assertEqual(self.run_it()["today"]["fresh"], 32)

    def test_accounts_own_their_replies_and_subagents_follow_the_chat(self):
        owner = lambda a: {"type": "session-owner", "accountUuid": a}
        self.write("one", owner(A), self.reply("m1"), owner(B), self.reply("m2"), self.reply("m3"))
        self.write("one/subagents/agent", self.reply("m4", isSidechain=True))
        (self.root / "claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": A, "emailAddress": "me@x.org"}}))
        (self.root / f"cache/claude-limits-{A}.json").write_text(json.dumps({"limits": [
            {"label": "Session (5-hour)", "percent": 0.9, "resetsAt": self.at(NOW + timedelta(hours=1))},
            {"label": "Weekly (7-day)", "percent": 0.5, "resetsAt": self.at(NOW + timedelta(days=1))}]}))
        (self.root / f"cache/claude-limits-{B}.json").write_text(json.dumps({"limits": [
            {"label": "Session (5-hour)", "percent": 1, "resetsAt": self.at(NOW - timedelta(hours=1))},
            {"label": "Weekly (7-day)", "percent": 0.2, "resetsAt": self.at(NOW + timedelta(days=1))}]}))
        out = self.run_it()
        self.assertEqual({a["id"]: a["fresh"] for a in out["today"]["accounts"]}, {A: 16, B: 48})
        self.assertEqual([(a["name"], a["current"], a["session"], a["weekly"]) for a in out["accounts"]],
                         [("me", True, 90, 50), ("", False, 0, 20)])
        self.assertEqual(out["switchTo"], B)

    def test_a_finished_week_is_reported_once(self):
        self.write("one", self.reply("m0", NOW - timedelta(days=10)), self.reply("m1", NOW - timedelta(days=5)),
                   {"type": "ai-title", "aiTitle": "<img src=x> [a](b)"})
        first = self.run_it()
        self.assertFalse(first["newReport"])  # nothing to announce on the first run
        text = Path(first["report"]).read_text()
        self.assertIn(r"\<img src=x\> \[a\](b)", text)
        self.write("one", self.reply("m2", NOW))
        later = NOW + timedelta(days=7)
        self.assertTrue(self.run_it(later)["newReport"])
        self.assertFalse(self.run_it(later)["newReport"])

    def test_habits_become_skill_ideas(self):
        for i in range(6):
            when = NOW - timedelta(days=i % 4, hours=1, minutes=i)
            self.write("one", self.reply(f"m{i}", when), self.prompt(f"check the latest from {'ann bob'.split()[i % 2]}", when, f"a{i}"),
                       self.prompt(f"please deploy the website now {i}", when, f"b{i}"),
                       self.prompt(f"yes, post it to ann {i}", when, f"c{i}"), self.prompt(f"i sent the message {i}", when, f"d{i}"))
        skill = self.root / "claude/skills/website-deploy/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: website-deploy\ndescription: >\n  Deploy the website\n  to production.\n---\n")
        flow = self.root / "flow"  # so that the skill is an installed one, not the person's own
        ideas = {i["kind"]: i for i in self.run_it(folder=flow)["skills"]}
        self.assertEqual(set(ideas), {"use", "create"})
        self.assertEqual(ideas["use"]["skill"], "website-deploy")
        self.assertIn("check the latest", ideas["create"]["text"])
        # Once the skill is in use there is nothing to suggest.
        self.write("one", self.reply("m9", content=[{"type": "tool_use", "id": "t", "name": "Skill", "input": {"skill": "website-deploy"}}]))
        self.assertEqual([i["kind"] for i in self.run_it(folder=flow)["skills"]], ["create"])

    def test_a_habit_your_own_skill_covers_is_not_suggested(self):
        self.write("one", self.reply("m1"), *(self.prompt(f"check the latest news {n}", NOW - timedelta(days=n % 4, hours=1, minutes=n), f"a{n}")
                                              for n in range(6)))
        flow = self.root / "flow"
        kinds = lambda folder: [i["kind"] for i in self.run_it(folder=folder)["skills"]]
        self.assertEqual(kinds(flow), ["create"])
        for home in (self.root / "claude/skills/check-latest", flow / "projects/shop/skills/check-latest"):
            home.mkdir(parents=True)
            (home / "SKILL.md").write_text("---\nname: check-latest\ndescription: Check the latest news\n---\n")
        # It is new, so it has no uses yet: in a folder of its own, and in Claude Code's.
        self.assertEqual(kinds(flow), [])
        self.assertEqual(kinds(None), [])

    def test_your_own_skill_covers_its_verb_about_a_subject_it_names(self):
        catalog = {"check-latest": ("Sweep Slack for new messages, from anybody or one person", "")}
        about = {n: collect.words(collect.spaced(n) + " " + d) for n, (d, _) in catalog.items()}
        habit = lambda verb, *said: {"verb": verb, "subject": said[0], "words": set(said)}
        message = next(iter(collect.words("message")))
        self.assertEqual(collect.best_skill(habit("check", message, "ann", "bob"), catalog, about, {"check-latest"}), "check-latest")
        self.assertIsNone(collect.best_skill(habit("send", message, "ann", "bob"), catalog, about, {"check-latest"}))
        self.assertIsNone(collect.best_skill(habit("check", "invoice", "ann", "bob"), catalog, about, {"check-latest"}))

    def test_the_workflow_lists_skills_and_agents_with_their_uses(self):
        flow = self.root / "flow"
        for path, name in (("skills/correct", "correct"), ("projects/shop/skills/ship", "ship")):
            (flow / path).mkdir(parents=True)
            (flow / path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: About {name}\n---\n")
        (flow / "agents").mkdir()
        (flow / "agents/skeptic.md").write_text("---\nname: skeptic\ndescription: Checks\n---\n")
        call = lambda id, tool, **asked: {"type": "tool_use", "id": id, "name": tool, "input": asked}
        self.write("one", self.reply("m1", content=[
            call("1", "Skill", skill="correct"), call("2", "Read", file_path="/a/skills/correct/SKILL.md"),
            call("3", "Agent", subagent_type="skeptic"), call("4", "Read", file_path="/a/skills/correct/notes.md")]))
        out = collect.collect(self.root / "claude", self.root / "state", self.root / "cache", self.root / "claude.json",
                              now=NOW, folder=flow)["workflow"]
        self.assertEqual([(s["name"], s["project"], s["uses"]) for s in out["skills"]], [("correct", "", 2), ("ship", "shop", 0)])
        self.assertEqual([(a["name"], a["uses"]) for a in out["agents"]], [("skeptic", 1)])

    def test_a_tip_names_a_skill_only_when_you_have_it(self):
        tips = [{"id": "toolErrors"}, {"id": "bigModel"}, {"id": "longChats"}]
        collect.add_skills(tips, {"correct"})
        self.assertEqual([t["skill"] for t in tips], ["correct", "", ""])

    def test_reading_again_counts_nothing_twice(self):
        self.write("one", self.reply("m1"), self.prompt("fix it now"))
        before = self.run_it()["today"]
        db = sqlite3.connect(self.root / "state/usage.db")
        db.execute("PRAGMA user_version = 0")
        db.close()
        self.assertEqual(self.run_it()["today"], before)

    def test_old_chats_are_forgotten(self):
        self.write("one", self.reply("m1"), self.prompt("a private request"), {"type": "ai-title", "aiTitle": "Private"})
        self.run_it()
        self.run_it(NOW + timedelta(days=60))
        db = sqlite3.connect(self.root / "state/usage.db")
        self.addCleanup(db.close)
        for table in ("sessions", "prompts", "replies"):
            self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)

    def test_broken_lines_and_no_history(self):
        self.assertEqual(self.run_it()["today"]["fresh"], 0)
        path = self.write("one", self.reply("m1"))
        with open(path, "a") as f:
            f.write('{"type":"assistant", nonsense\n[1,2]\n{"type":"assistant","sessionId":"s1","timestamp":"never"}\n')
        self.assertEqual(self.run_it()["today"]["fresh"], 16)


if __name__ == "__main__":
    unittest.main()
