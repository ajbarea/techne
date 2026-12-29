---
description: "Make a Google Vids video with your digital-twin avatar: script, one checked take per clip, animated overlays and word captions, a song, a measured mix and a transcript gate on the final cut."
---

# `graphe:vids`

Make a short video in Google Vids with your own AI avatar: write the script, lint it, approve it after reading it aloud, then generate one take per clip, check it without playback and retake until it passes. Add a song from Vids' own music generator, draw animated overlays and word captions locally, mix to a measured level, and check that every word survives in the final cut.

Part of [graphe](../plugins/graphe.md): `/plugin install graphe@techne`. It needs `ffmpeg`, `uv` and a browser signed in to your Google account with Vids access.

## When to use

- "Make a Google Vids video of me skating a mega ramp," or "turn this Vids script into a Short."
- A Google Vids project with your personal avatar (Vids calls it **Me**).
- Checking a finished clip or export for slop before it is posted.
- Turning a still illustration into a seamless idle loop with Vids' Animate tab, scored on loop seam, breathing, blink length and identity ([`references/idle-loop.md`](https://github.com/ajbarea/techne/blob/main/plugins/graphe/skills/vids/references/idle-loop.md)).

## Usage

```
/graphe:vids
```

It drives the Vids editor in a browser you are signed in to, so sign in to Google first. The scripts also run on their own:

```
python3 scripts/check_script.py script.md               # lint the script
python3 scripts/check_script.py --prompt S2 script.md --version Short   # paste-ready prompt, looks written out
uv run --no-project --python '>=3.10' --with faster-whisper python3 scripts/transcript_gate.py script.md final.mp4 --version Short
uv run --no-project --python '>=3.10' --with pillow --with fonttools python3 scripts/overlay.py spec.json bands/
python3 scripts/assemble.py --video cut.mkv --out final.mp4 --band bands/s1@0 --music song.wav
python3 scripts/studio_upload.py upload.json upload      # a YouTube Studio step for the Playwright MCP
```

The paths are relative to `plugins/graphe/skills/vids/`. The overlay spec format is in [`references/overlay-spec.md`](https://github.com/ajbarea/techne/blob/main/plugins/graphe/skills/vids/references/overlay-spec.md), and what each Vids menu offers is in [`references/features.md`](https://github.com/ajbarea/techne/blob/main/plugins/graphe/skills/vids/references/features.md).

## What it checks

- Every take's spoken line word for word against the script, from a local whisper transcript with its voice filter on, and each take's frames on a contact sheet: props that appear from nowhere, a line said twice, framing wider than asked, lettering that drifts.
- Every coined or in-house name the script says, such as an agent's nickname, explained in the YouTube description or on screen.
- The final mix: every word and every key term still heard under the song, and no stock line whisper invents over music. A word the small whisper model fails is heard again by a larger one before it counts as lost.
- The overlays, before a frame is drawn: no character the font cannot draw, nothing under a Short's title and buttons, captions that light one word and never overlap.
- The render itself: every looped image and the output are bounded in time.

## Notes

- Describe the clothes in every prompt; an avatar left undressed in the prompt renders shirtless.
- Generated takes and songs are temporary until inserted into the timeline: insert a song the moment it passes. With a scene selected, Insert becomes Replace and overwrites it.
- A long session can grow the editor tab to several GB; close and reopen the browser when it lags.
- The upload steps check the channel in YouTube's avatar menu before they change anything, since YouTube opens whichever signed-in account Google lists first. Name the channel in the `## vids` section of your repo's `.claude/skill-context.md`; a school (.edu) account is refused, and a comment goes only on a video of that channel. A file you have already watched and approved goes straight to Public with **AI use: Yes**, tied to that file's sha256; any other goes up Unlisted for a phone check. The steps upload only a Short (square or vertical, 3 minutes at most).

The click-level steps are in [`references/playwright.md`](https://github.com/ajbarea/techne/blob/main/plugins/graphe/skills/vids/references/playwright.md).

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/graphe/skills/vids/SKILL.md) holds the full instructions Claude follows for this skill.
