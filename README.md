# Claude Usage for the Omarchy bar

What you used [Claude Code](https://code.claude.com) for, the tokens it took, and what to do differently next time.

![Omarchy bar widget](https://img.shields.io/badge/Omarchy-bar%20widget-1f6feb)
![Languages: English and Arabic](https://img.shields.io/badge/languages-English%20%7C%20Arabic-6f42c1)
[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE)

- **In the bar:** new tokens today
- **Usage:** today, this week or last week, with tokens compared with the period before, prompts, chats, models, a chart by day and what you worked on
- **Accounts:** if you switch between several Claude accounts, the limits and tokens of each, and a nudge when the one in use is nearly full
- **Advice:** tips worked out from your own numbers, and skills for requests you keep repeating: one you already have, one to install, or one to create
- **Workflow:** your own skills and agents with how often each was used, a click away from editing, and buttons to add or improve them with Claude. Tips and suggestions prefer the skills you already have
- **Weekly report:** a notification when a new week starts, and a Markdown report that stays after Claude Code deletes the old transcripts

Left click opens the card, right click refreshes.

## Install

```bash
omarchy plugin add https://github.com/Baraa-Rj/omarchy-claudeusage.git --enable
```

It needs a version of [Omarchy](https://omarchy.org) with plugin support (4 or newer). To remove it: `omarchy plugin remove baraa.claudeusage`.

## Requirements

Python 3 (standard library only), `wl-copy`, and Claude Code. Account limits are read from what Omarchy's own Agents widget last fetched, so they show only while that is on.

The first run reads all recent transcripts and can take a couple of minutes. After that only new lines are read, every 15 minutes.

## Your skills and agents

By default the Workflow view shows what is in `~/.claude/skills` and `~/.claude/agents`. If you keep yours in one folder of their own, name it:

```bash
omarchy bar set baraa.claudeusage workflowDir "~/my-workflow"
```

It is laid out as `skills/<name>/SKILL.md`, `agents/<name>.md` and, for skills that belong to one project, `projects/<project>/skills/<name>/SKILL.md`. Claude Code still needs to find them, for example through links in its own folders. If the folder has a `link.sh`, Claude is told to run it after adding a skill.

## Your data

The collector only reads local files and never uses the network:

- transcripts in `~/.claude/projects`
- the signed-in account's id and email in `~/.claude.json`
- the names and descriptions of your skills and plugins

It keeps token counts, chat titles and your prompts (up to 300 characters each, for 35 days) in `~/.local/state/omarchy/baraa.claudeusage/`, which only your user can open. Weekly reports in there are kept until you delete them, and they contain chat titles, so look before you share one.

Only these buttons start a Claude session, which uses your plan: **Create it**, **Ask Claude for ideas**, **Add one with Claude** and **Improve with Claude**.

## What it doesn't count

Chats on claude.ai, in the phone apps or on other computers, and Claude Code's background requests, such as writing chat titles.

English and Arabic are included; the widget follows Omarchy's language.

## Tests

```bash
node --test
python3 -B tests/test_collect.py
```

## More for the Omarchy bar

- [System Stats](https://github.com/Baraa-Rj/omarchy-sysstats): CPU, memory, temperature and the busiest processes
- [Job Tracker](https://github.com/Baraa-Rj/omarchy-jobtracker): count your job applications with one click
- [BongoCat](https://github.com/Baraa-Rj/omarchy-bongocat): your BongoCat's state, mood and pomodoro

## License

[MIT](LICENSE)
