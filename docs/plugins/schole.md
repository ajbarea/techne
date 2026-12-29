---
description: schole plugin, a Brightspace (D2L) course-site reader for Claude Code. Lists every assignment with its due date and your state, writes due-soon reminders, reports new announcements and content, and files course files into class repos, after one browser sign-in.
---

# schole

schole (σχολή, school) reads a Brightspace (D2L) course site, such as RIT's myCourses, for Claude Code. It reports new announcements and new or updated content since a time, what is due in the next two weeks, and what came due without a submission, and it keeps a ledger of every assignment, quiz, discussion topic and calendar event in every current course with its due date and your own state. You sign in once in a real browser window; after that it reads the site's own REST API headless with that session.

It only reads. Every request is a GET on a fixed allowlist (enrollments, announcements, the content outline, assignment folders and your own submissions to them, quizzes, discussion forums and topics, your calendar, and the student Assignments and Quizzes pages for submission and attempt state), and anything else is refused before it is sent. It never opens a content page, because Brightspace marks a page read, and its module complete, when you view it. The one exception is `schole-fetch --download`, which fetches each new content file through the API's file route (`content/topics/<id>/file`, admitted only for that command); Brightspace may count that as viewing the file, as it does for its own zip download. It never types into a sign-in, SSO or Duo page.

## Use it when

- You ask what is due, what is new in your courses, or whether you missed a deadline.
- You want every assignment in every course in one list, including ones due months out or with no due date.
- You want course announcements without opening the site.

## Install

```text
/plugin marketplace add ajbarea/techne
/plugin install schole@techne
```

## Needs

[uv](https://docs.astral.sh/uv/) and Playwright's Chromium. On WSL the sign-in window needs WSLg (Windows 11).

Claude Code in the terminal or the desktop app. The plugin ships commands in `bin/`, and claude.ai and Cowork do not install a plugin that has one ([plugin reference](https://code.claude.com/docs/en/plugins-reference#standard-layout)).

## Set up

Ask Claude to run `/schole:setup`. It follows the [setup runbook](https://github.com/ajbarea/techne/blob/main/plugins/schole/AGENTS.md): it installs the browser and has you sign in once:

```text
!schole-login --site https://mycourses.example.edu --term 2261 --timezone America/New_York
```

`--site` is your course site's https origin, `--term` is text every current course code contains, and `--timezone` is optional.

## Skills

| Skill | Use it to |
|---|---|
| [`schole:courses`](../skills/courses.md) | Report new announcements and content, what is due, and what came due unsubmitted. |
| [`schole:setup`](../skills/schole-setup.md) | Install the browser and sign in to the course site once. |

epistole's [`catch-me-up`](../skills/catch-me-up.md) also runs the course sweep when schole is installed, so one catch-up covers mail and courses.

## Commands and tools

| Command | What it does |
|---|---|
| `schole-login --site URL --term TEXT [--timezone ZONE]` | Opens a browser window on the site and waits up to 10 minutes for you to sign in. The options are saved in `schole.toml`; later runs may omit them. |
| `schole-login --status` | Checks the sign-in headless and prints the site, the term filter and `signed in` or `needs login`. Exits 0 only when signed in. |
| `schole-sweep [--since EPOCH]` | Prints what changed since `EPOCH` (epoch seconds; default 24 hours ago) and what is due. |
| `schole-ledger [--open] [--record] [--state FILE]` | Prints every dropbox, quiz, discussion topic and calendar event in every current course, soonest first, with its due date (or `due date missing`) and your own state. An item new or changed since the last `--record` ends in `NEW` or `NEW (changed)`; the first recorded run marks nothing. `--open` leaves out items known to be done. State lives in `~/.local/state/schole/ledger-state.json`. Output lines: `OK`, `APIFAIL`, `ITEM`, `SKIP`. |
| `schole-remind [--needs-you FILE] [--alerts FILE] [--dry-run]` | The daily reminder run: reads and records the ledger, then keeps one line per open item in a to-do file (see [Daily reminders](#daily-reminders)). `SCHOLE_NEEDS_YOU` and `SCHOLE_ALERTS` set the two files. Output lines: `LINE`, `DROP`, `PUSH`, `APIFAIL`. |
| `schole-fetch --list [--classes DIR] [--state FILE] [--record]` | Prints the modules whose files are new or changed since the last `--record`, from the content tree alone: nothing is opened or downloaded. With `--classes`, each course also names its class repo (the one git repo for the course that holds `AGENTS.md`) and how many new files it already holds by title. State lives in `~/.local/state/schole/fetch-state.json`; `SCHOLE_STATE_HOME` (or `XDG_STATE_HOME`) moves it. Output lines: `COURSE`, `MODULE`, `APIFAIL`. |
| `schole-fetch --download --classes DIR [--state FILE] [--dry-run] [--all]` | Downloads each course's new and updated content files, and every announcement in full, into its class repo under `mycourses/` (see [Course files](#course-files)). State lives in `~/.local/state/schole/sync-state.json`. Output lines: `COURSE`, `FILE`, `BASELINE`, `APIFAIL`, `SKIP`, `REFUSED`. |

Exit codes: `0` success, `1` a missing or bad setting (`schole.toml`, `--site`, `--timezone`, `--classes`, a damaged state file, or one that cannot be saved) or a sign-in that did not finish (a closed window, or a login that ran out of time), `2` an unknown option, a `--since` that is not a number, or `schole-fetch` without `--list` or `--download`, `3` `needs login`, `4` the course site failed or the browser could not run (Chromium missing, profile in use), `5` `schole-remind` found no course for the term, `127` uv is not on PATH. `--help` on each command lists them with examples.

`schole-sweep` prints a header line (`<site> since <time>: N courses`, with `, N skipped` when the skip list hid any), then for each course an `OK` or `APIFAIL` line followed by that course's lines:

| Line | Meaning |
|---|---|
| `OK <course> :: news N topics N dropbox N` | The course was read. |
| `APIFAIL <course> :: news:404` | That part of that course could not be read; the rest still was. |
| `ANNOUNCE <course> :: <title> :: <time> :: <body start>` | An announcement posted after the window start. |
| `CONTENT <course> :: <title> :: <time> :: UNREAD\|seen` | Content changed after the window start. |
| `DUE <course> :: <assignment> :: <due time> :: <state>` | Due within two weeks. The state is `NOT SUBMITTED`, `<n> submitted`, or `NOROW`, `LISTFAIL <status>` or `state unknown` when it could not be checked. |
| `PASTDUE <course> :: <assignment> :: <due time> :: <state>` | Came due inside the window. The state is `NOT SUBMITTED`, `<n> submitted`, or `NOROW`, `LISTFAIL <status>` or `state unknown` when it could not be checked. |
| `SKIP <course> :: <assignment> :: <reason>` | Would be `DUE` or `PASTDUE`, but you skip it: it is on the [skip list](#skip-list), or its title is tagged optional. It is not work to do. |

`schole-ledger` prints a header line (`<site>: N courses, N items, N NEW`), then for each course an `OK` or `APIFAIL` line followed by one line per item:

| Line | Meaning |
|---|---|
| `OK <course> :: dropbox N quizzes N discussions N events N` | Every list in the course was read. |
| `APIFAIL <course> :: quizzes:500` | That list could not be read; its items are missing from this run and are not new again once it reads. |
| `ITEM <course> :: <kind> :: <name> :: <when> :: <state>` | One item. `<kind>` is `dropbox`, `quiz`, `discussion` or `event`. `<when>` is `due <time>`, `due date missing` (with `(closes <time>)` when only the availability end is set), or `on <time>` for an event. A trailing `:: NEW` or `:: NEW (changed)` may follow. |
| `SKIP <course> :: <kind> :: <name> :: <reason>` | An item you skip, in place of its `ITEM` line: it is on the [skip list](#skip-list), or its title is tagged optional. |

The state of a dropbox is `submitted <date>` (`by the group` for a group folder), `NOT SUBMITTED`, or `graded with no submission`, from Brightspace's own record of your submissions; a closed folder refuses that record, so its state comes from the Assignments page (`<n> submitted (list page)`). A quiz is `attempted <used>/<allowed>` or `NOT ATTEMPTED 0/<allowed>`, from the Quizzes page, since the attempts API needs a grader's permission. A discussion topic is `posts not checked`: reading its posts could mark them read. An event is `calendar event`; events that only mirror a listed dropbox, quiz or topic are left out.

## Daily reminders

`schole-remind` is meant to run once each morning. It keeps one line per open dropbox, quiz or discussion topic under the `Needs you` heading of a markdown to-do file you name:

- the day a new item appears (`new`, or `new, due date missing`), and the day a calendar event appears;
- when it has less than 8, 3 and 2 days left, and in its last 24 hours (`due in 5 days, not submitted`, `due tomorrow`, `due today`). Stages count hours, not dates, so a deadline at 12:00 AM gets its last line, and its push, the morning before;
- once if it came due in the last week without a submission (`came due, not submitted`);
- again whenever its name or due date changes (`its date changed` when it moves out of range).

Each line ends in `<!-- schole:<item> -->`, so the next run replaces it in place, wherever you moved it, and removes it once the item is submitted. A line you delete stays deleted until the item reaches its next stage. An item you skip gets no line, and its old line is removed. A `schole.toml` that does not load (a malformed skip entry, say) gets its own line until a run reads again. In an item's last 24 hours it also appends one JSON line with `"wake": true` to the `--alerts` file, for a watcher that sends a push. A `needs login`, a site, network or browser failure, or a term filter that finds no course gets its own line, and one alert a day, until a run reads the site again, so a lapsed sign-in cannot hide a deadline. Without a to-do file it only prints and records nothing, so a run by hand cannot use up the daily run's lines or pushes. It never submits anything.

Two systemd user units in [`plugins/schole/systemd/`](https://github.com/ajbarea/techne/tree/main/plugins/schole/systemd) run it at 07:00 every day: copy them to `~/.config/systemd/user/`, set the two `Environment` lines, and run `systemctl --user enable --now schole-remind.timer`.

## Course files

`schole-fetch --download --classes DIR` finds each course's class repo the way `--list` does (the one git repo in `DIR` named for the course number that holds `AGENTS.md`), then downloads every file topic that is new or changed since it last delivered it, and writes each announcement as `mycourses/announcements/<date>-<title>.md` with its full text. Files land under `mycourses/<module>/`, kebab-cased, and are left uncommitted for the repo's own filing rules.

| `FILE` ends in | Meaning |
|---|---|
| `NEW <path>` | Written. |
| `PRESENT <path>` | The repo already holds these exact bytes at `<path>`, under any name; nothing written. |
| `UPDATED <path>` | The course changed a file schole wrote and nobody edited since; replaced. |
| `BESIDE <path>` | A file is already at that name and is not schole's unedited copy, so the new one lands beside it, dated. Nothing you changed is ever written over. |
| `SAME` | The course touched the file but its bytes did not change. |
| `WOULD WRITE <path>` | `--dry-run` only. |

A `BASELINE <course> :: N files ...` line counts the files the first run recorded without downloading.

The first run records the files already on the site as delivered without downloading them, since a repo filled by hand already holds what it keeps; it still files every announcement. `--all` downloads those files too: run it with `--dry-run` first to see what a repo is missing. Each file and announcement is delivered once per version: one you delete after filing it does not come back unless the course changes it. Nothing is written through a symlink or outside the repo (`REFUSED`), and files over 200 MB are skipped (`SKIP`). Brightspace may count a downloaded file as viewed, as it does for the zips the site's own Download button builds.

## Configuration

`~/.config/schole/schole.toml` holds three keys written by `schole-login`, and the skip and keep lists you write yourself. An unknown key is an error. `schole-login` rewrites only its three keys' lines and keeps every other line; it refuses, changing nothing, a file that is not valid TOML.

```toml
site = "https://mycourses.example.edu"
term = "2261"
timezone = "America/New_York"   # optional, an IANA name
```

### Skip list

Course work you have decided not to do goes in `[[skip]]` entries, each with a `reason`. The sweep then prints it as `SKIP` instead of `DUE` or `PASTDUE`, the ledger prints `SKIP` instead of `ITEM`, and `schole-remind` writes no line for it.

```toml
[[skip]]
course = "CSCI.739*"       # the course name or code
title = "Homework 5"       # the item's title
reason = "optional bonus"

[[skip]]
course = "CISC.896*"
title = "Weekly Report*"   # every weekly report, the ones not posted yet too
reason = "colloquium reports are not done"

[[skip]]
id = "1234567:dropbox:2298674"   # one item, by the key in its reminder line's marker
reason = "dropped"
```

`course` and `title` take `*` (any text) and `?` (one character) and must match the whole text, ignoring case and runs of spaces; every other character, `[` included, matches itself. `course` matches the course's full name or its code. Output cuts text over 90 characters short with `…`, so end a glob with `*` rather than copying a cut name or title. Give both, or give `id` alone.

An item whose title carries an optional tag (bonus, extra credit or optional) as a label at either end is skipped without an entry: "Bonus: reading" or "Optional - essay" at the start (a colon, or a dash with a space after it), "Assignment 4 (bonus)" in brackets at the end, or "Quiz 5 - Extra Credit" after a colon or a spaced dash at the end. A title that only mentions one ("Homework 3 + bonus problem", "Bonus reading", "Lab 6 (optional) and Lab 7 report", "Final (non-optional)") is not. To do a tagged item anyway, list it under `[[keep]]`, which takes the same keys; an explicit `[[skip]]` entry still wins.

```toml
[[keep]]
course = "CSCI.739*"
title = "Optional: paper review"
reason = "doing this one"
```

A malformed entry (no reason, a title without a course, an unknown key) stops the sweep, the ledger and the reminders with a message naming the entry and the shape it needs (signing in and fetching files still work), and the daily `schole-remind` puts that message in the to-do file and pushes it once a day.

`SCHOLE_HOME` moves the whole folder, the profile included; it must be absolute or start with `~`.

## Why the browser

Brightspace's API needs an OAuth app your institution registers; students cannot register one. Claude Code's own Chrome integration is not supported under WSL. A browser profile you sign into once, read with GET requests only, works for any student account at any school that runs Brightspace.

## Privacy

- schole runs on your computer. The browser profile in `~/.config/schole/profile` holds your course site's session, including a copy of its session cookies in `session-cookies.json` (readable by you only) that schole refreshes after each run once the site accepts the session, so the sign-in survives the browser closing. It never leaves the machine; treat the folder like a password.
- `session-cookies.json` holds only the course site's own session cookies. Cookies set by the sign-in provider are not kept.
- Nothing is sent anywhere but your course site, and the course text it prints goes to the model you already run in Claude Code.
- To sign out here, delete `~/.config/schole/profile`, which removes the saved cookies too. This does not end the session on the site's server.

## Troubleshooting

- **`needs login`, exit 3.** The site's session ended. Brightspace ends it after an idle timeout the school sets, and on a password change. A refused cookie restore can also cause it. The line ends with when the site last accepted the session, if it ever did. Run `!schole-login`.
- **Zero courses.** The term filter matches no course code. Run `!schole-login --site <site> --term <code>` with the text your current courses' codes contain.
- **`APIFAIL <course> :: news:404`.** That part of that course could not be read; the rest still was. Check it on the site yourself.
- **`schole: ... is not schole-ledger state`.** The ledger state file is damaged; move it aside, and the next recorded run starts over with nothing marked NEW.
- **`schole: the course site failed (...); try again later.`** The site did not answer. Exit 4.
- **`the browser profile is in use; close the schole-login window and try again`.** Another schole browser is open on the same profile.
- **`Chromium is not installed for schole; run: ...`.** Run the command it prints. On Linux, if the browser then fails for missing libraries, run `uv run --no-project --with playwright==1.63.0 playwright install-deps chromium`.
- **`the browser window closed before the site answered`.** Run the command again and leave the window open.
- **`schole: could not restore the saved sign-in` or `could not save the sign-in`.** The cookie file could not be read into the browser or written. The next run signs in again if the site's session is gone.
- **No window opens on WSL.** The login window needs WSLg (Windows 11).
