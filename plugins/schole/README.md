# schole

Brightspace (D2L) course sites for Claude Code, read through the site's API after one browser sign-in: every assignment, quiz and discussion with its due date and your state, due-soon reminders, new announcements and content, and course files filed into your class repos. It never submits or posts.

```
/plugin marketplace add ajbarea/techne
/plugin install schole@techne
```

Then run `/schole:setup`.

`schole-ledger` lists every assignment, quiz, discussion topic and calendar event in every current course with its due date (or "due date missing") and your own state, marking what is new since the last `--record`; `schole-remind`, run each morning, keeps due-soon lines for open items in a to-do file. `schole-fetch --list --classes DIR` shows which course modules hold new or changed files and which of them a class repo already has by title; it reads the content tree only and downloads nothing. `schole-fetch --download --classes DIR` downloads new and updated files and full announcements into each class repo's `mycourses/` folder, skipping any file the repo already holds by content. Install, first use and troubleshooting: [https://ajbarea.github.io/techne/plugins/schole/](https://ajbarea.github.io/techne/plugins/schole/). Setup runbook: [AGENTS.md](AGENTS.md).
