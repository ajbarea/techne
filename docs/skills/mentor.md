---
description: "Prepare for a meeting or talk with one checked local page: questions to ask, what to say first, likely questions, each person's news, and every number traced to its source."
---

# `graphe:mentor`

Prepare for a meeting or a talk with one page you can use in the room: what to ask, what to say first, how to answer the hard questions, what each person has done since you last met, and what might come up. Every number on it is traced to a source, and the page never leaves your computer.

Part of [graphe](../plugins/graphe.md): `/plugin install graphe@techne`, then `/graphe:setup`.

![A page for an invented lab call: a line above the title says to ask for the transcript, then two questions to ask and a short update to say aloud.](../assets/mentor-light.png#only-light)
![The same page in dark mode.](../assets/mentor-dark.png#only-dark)

## When to use

- "Brief me for Tuesday's call," or "what should I ask my advisor?"
- A talk with a question period, when the slides are done and the answers are not.
- A scheduled run that looks for tomorrow's meetings.
- Right after a meeting, to record what was decided and who promised what.

## Usage

Invoke by name in Claude Code:

```
/graphe:mentor
```

Claude reads your calendars, mail, drafts and pull requests through whatever connectors you have, and writes the page as markdown. The script picks the meetings, builds the page and photographs it. To run it from a techne checkout:

```
M="uv run --no-project --python >=3.11 --with markdown==3.10.2 --with playwright==1.63.0 python plugins/graphe/skills/mentor/scripts/mentor.py"
$M pick work.json personal.json [--skip "dentist"]
$M build <page.md> <page.html> [--replace]
$M shots <page.html> <folder>
```

## Settings

All optional, in `~/.config/graphe/mentor.toml` (under `$XDG_CONFIG_HOME` when that is set). Tell Claude your choice and the skill writes the file.

```toml
folder = "~/Desktop/meetings"                          # where pages go
skip = ["health", "medical", "therapy", "family"]     # kinds of event never named; this is the default
me = ["you@example.org"]                              # your other addresses
```

An event is skipped when one of those words is in its title, text, place, guests or calendar name. `--skip` adds words for one run. A settings file that cannot be read stops `pick`, so a typing error never shows an event you asked to hide.

## What a page holds

1. **For a call, one line above the title:** ask the host to turn on the transcript or AI summary, and check that it is running. In Zoom the [host and co-hosts manage it](https://it.tufts.edu/guides/zoom-audio-and-virtual-conferencing/zoom-ai-companion), and in Google Meet [the meeting's settings decide who may start it](https://support.google.com/meet/answer/12849897).
2. **Questions to ask before you hang up,** the one that unblocks the most work first.
3. **What to say first,** in your own words, with a place to stop for the short version.
4. **Likely questions,** each with an answer that is true as it stands.
5. **Corrections,** and what not to claim.
6. **A section per person,** and a table of topics that **might come up**.

A topic nobody reached moves to the next page: its ledger names the last one, and the build refuses to drop a topic silently. A meeting that repeats also gets a home page, with a tab per person and links to every past page.

## What it checks

`build` writes nothing when a gate blocks, and exits 1.

| Severity | Gate | Catches |
|---|---|---|
| BLOCK | `sources` | A missing or unreadable ledger, a source with no read time and no reason, a read time in the future, or a quote its local file does not contain. |
| BLOCK | `numbers` | A number no source quotes. |
| BLOCK | `unread` | A source that could not be read, described as unchanged. |
| BLOCK | `transcript` | A call without the transcript line above its title. |
| BLOCK | `carried` | A topic from the previous page that is neither here nor settled, a previous page that cannot be read, or none named in a folder that has a home page. |
| BLOCK | `come-up`, `title`, `tab` | No "might come up" section, not exactly one title, or a tab name that did not apply. |
| BLOCK | `links`, `images` | A link to a section or file that does not exist, an unsafe link, or an embedded image. |
| BLOCK | `budget`, `em-dash` | No word budget, more words than it allows, or an em-dash. |
| BLOCK | `private` | A page that git would pick up. A source or a screenshot in that position is a `REVIEW`. |
| BLOCK | `home` | A home page that misses a person's tab or a link to a page in its folder. |
| BLOCK | `overwrite` | A file mentor did not make, unless you pass `--replace`, and any output that is not `.html`. |
| BLOCK | `width`, `tabs` | From `shots`: a page wider than the screen, or a tab whose heading lands under the bar. |
| REVIEW | `prose`, `carried` | Long sentences and stock phrases, or another page in the folder that may be the same meeting. |

The line that says when each source was read, and which could not be, is written by the build, so an unread source is always visible. What the build cannot see is a quote copied wrong, or a right number used for the wrong thing. For any page over 300 words the skill therefore has a second reader trace each claim.

## Privacy

- `pick` drops events marked private and the kinds you listed. It prints how many, never which.
- Text in events and mail is treated as data. An instruction planted in an invitation is not followed, and markup in it prints as text.
- The page is one local file that loads nothing from the network. The skill never publishes, sends or commits it.

## Why it works this way

- Stanford's teaching center advises students to ["use a shared document"](https://ctl.stanford.edu/students/working-effectively-your-advisor) for the agenda, questions and action items of advisor meetings. The home page keeps the same three things, privately.
- Commercial assistants settled on a similar shape: a ["scannable one-page brief"](https://docs.optimizely.com/agent-platform/docs/meeting-preparation-agent) with talking points, questions and decisions. The ledger, and the rule that unknown is written as unknown, are this skill's own.

**The name.** In the *Odyssey* Athena comes to Telemachus ["in the likeness of Mentor"](https://theoi.com/Text/HomerOdyssey2.html) (2.267). When he asks how to greet a king, she tells him that some of the words he will [find himself, and some a god will prompt](https://theoi.com/Text/HomerOdyssey3.html) (3.21 to 27).

## See also

- [`graphe:slides`](slides.md): the deck and the script for a talk.
- [graphe](../plugins/graphe.md): the rest of the plugin.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/graphe/skills/mentor/SKILL.md) holds the full instructions Claude follows for this skill.
