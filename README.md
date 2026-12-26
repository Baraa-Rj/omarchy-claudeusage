# Claude Usage for the Omarchy bar

What you used [Claude Code](https://code.claude.com) for, the tokens it took, and what to do differently next time.

- **In the bar:** new tokens today
- **Usage:** today, this week or last week, with tokens compared with the period before, prompts, chats, models, a chart by day and what you worked on
- **Accounts:** if you switch between several Claude accounts, the limits and tokens of each, and a nudge when the one in use is nearly full
- **Advice:** tips worked out from your own numbers, and skills for requests you keep repeating: one you already have, one to install, or one to create
- **Weekly report:** a notification when a new week starts, and a Markdown report that stays after Claude Code deletes the old transcripts

Left click opens the card, right click refreshes.

## Install

```bash
omarchy plugin add https://github.com/Baraa-Rj/omarchy-claudeusage.git --enable
```

## Requirements

Python 3 (standard library only), `wl-copy`, and Claude Code. Account limits are read from what Omarchy's own Agents widget last fetched, so they show only while that is on.

The first run reads all recent transcripts and can take a couple of minutes. After that only new lines are read, every 15 minutes.

## Your data

The collector only reads local files and never uses the network:

- transcripts in `~/.claude/projects`
- the signed-in account's id and email in `~/.claude.json`
- the names and descriptions of your skills and plugins

It keeps token counts, chat titles and your prompts (up to 300 characters each, for 35 days) in `~/.local/state/omarchy/baraa.claudeusage/`, which only your user can open. Weekly reports in there are kept until you delete them, and they contain chat titles, so look before you share one.

Only two buttons start a Claude session, which uses your plan: **Create it** and **Ask Claude for ideas**.

## What it doesn't count

Chats on claude.ai, in the phone apps or on other computers, and Claude Code's background requests, such as writing chat titles.

English and Arabic are included; the widget follows Omarchy's language.

## Tests

```bash
node --test tests/
python3 -B tests/test_collect.py
```

## License

[MIT](LICENSE)
