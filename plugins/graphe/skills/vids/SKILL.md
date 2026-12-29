---
name: vids
description: "Make a short video in Google Vids with the user's own AI avatar (Vids' Me avatar): write and lint the script, generate one take per clip and check it without playback (contact sheet and a transcript diffed against the script), retake until it passes, add a song from Vids' music generator, draw animated overlays and word captions, mix to a measured level, gate the final mix on its transcript, and upload to YouTube with the AI disclosure. Use when the user asks for a Google Vids video, a Short or skit starring their avatar or digital twin, a still image animated into a seamless idle loop, a screen recording of the user's own app to cut in, or a check of a Vids clip or export for slop. Not for a talk deck or its recording (graphe:slides), and not for editing footage outside Google Vids."
---

<!-- budget: 1200 words -->
# Google Vids video maker

`<skill-dir>` is the directory holding this SKILL.md, and `<plugin-root>` is the plugin's root directory, two levels above it.

Before writing a script or placing an overlay, read `<plugin-root>/_shared/lessons/common.md` and `<plugin-root>/_shared/lessons/vids.md`: they hold what past videos taught and name the Short to beat.

Make the video in this order, and stop at the user's approval before anything is generated. Click-level steps: [references/playwright.md](references/playwright.md); script rules: [references/vids-rules.md](references/vids-rules.md); what each Vids menu offers: [references/features.md](references/features.md). To animate a still image into a seamless idle loop instead, follow [references/idle-loop.md](references/idle-loop.md); the same stop applies, with the user approving the still and the prompt.

**Needs:** a browser signed in to the user's Google account with Vids access (Playwright MCP), `ffmpeg`, and `uv`. The scripts run as `uv run --no-project --python '>=3.10' --with faster-whisper python3 <skill-dir>/scripts/transcript_gate.py`, `uv run --no-project --python '>=3.10' --with pillow --with fonttools python3 <skill-dir>/scripts/overlay.py`, plain `python3` (3.9 or newer) for `check_script.py`, `cut.py`, `assemble.py` and `studio_upload.py`.

## 1. Write the script and get it approved

Write one segment per clip, 15 seconds or less. Each segment has five fields: `Environment & Lighting`, `Avatar (Wardrobe & Physicality)`, `Visual Overlay`, `Spoken Script` (one line in double quotes) and `Vocal Direction`. Each clip is generated alone, so describe each set and outfit in full once in the header, as a look (`- **{desk}:** A tidy oak desk…`), and write `{desk}` in every segment that uses it: `--prompt` writes it out. The more concrete the scene, the fewer the retakes ([what to describe](references/vids-rules.md#describe-the-scene)). Show what the work does well; a script never volunteers a flaw. Add a header line `Key terms: 'context rot', 'START HERE'` naming the words the video exists to teach, and `Names: 'Heph'` for each coined or in-house name it says, explained in the YouTube description or on screen (`Known names:` for public ones). The lint refuses any other shape and a capitalised spoken name on no list; the transcript gate refuses a mix that loses a term.

Lint it and fix every problem:

```bash
python3 <skill-dir>/scripts/check_script.py path/to/script.md
```

The user reads it aloud and approves it before any generation. Vids shows no count of generations left, so check its usage page against the segments plus a retake or two each.

## 2. Make each segment

Open Vids, start a Blank video and set the canvas with the Video size control (Portrait 9:16 for a Short). Then, for every segment:

1. Print its prompt: `check_script.py --prompt S2 script.md` (add `--version Short` for a script with a Long and a Short). It writes the looks out, makes the gesture times clip-relative, asks for one continuous shot, and leaves the overlay text out, which Vids would draw as garbled lettering.
2. **AI Video** > **Create**, add the **Me** avatar, then insert the prompt with `keyboard.insertText` and read it back (never `fill()`, which deletes the avatar chip; `keyboard.type` drops a long prompt's end).
3. Add ingredients for continuity: the previous clip's last frame, or a prop rendered locally (a sticky note that must read 'START HERE' comes out legible when given as an image).
4. Set orientation, resolution and duration in Generation settings, not in the prompt.
5. Generate one take and download it.
6. Check it without playback: an ffmpeg contact sheet at 2 fps for the frames, and `transcript_gate.py script.md take.mp4 --segment S2 [--version Short]` for the words. A take that fails is retaken, with the prompt refined against what went wrong.
7. Insert the take that passes. Press Escape or click the empty timeline first: with a scene selected, **Insert** becomes **Replace** and overwrites that scene.

Trim a silly intro or ending freely; the outfit may change when the script wants it. Takes vanish on reload until inserted, and the tab grows to several GB: insert what you keep, and close and reopen the browser when it lags.

## 3. Music, overlays, mix and export

Generate the song in Vids' **Music** panel before any outside tool, and press **Insert** the moment it passes its check (`transcript_gate.py --expect-silence song.wav` for an instrumental): a Music result that was never inserted is gone after a reload. Pull the WAV with the recipe in playwright.md step 40.

Wait for **Saved to Drive**, then File > Download > MP4. An export started before the save can be the previous version.

`cut.py` joins raw takes, trimming and reframing each, and flags dead air at every join ([references/cut.md](references/cut.md)).

Record the user's own app yourself; open on the whole app, unzoomed ([references/screen-capture.md](references/screen-capture.md)).

Animated overlays and word captions are drawn locally, from a timeline spec timed to the cut's word stamps; each scene's captions take its start in the cut as `offset` ([references/overlay-spec.md](references/overlay-spec.md)):

```bash
uv run --no-project --python '>=3.10' --with faster-whisper python3 <skill-dir>/scripts/transcript_gate.py script.md cut.mkv --words-out words.json
uv run --no-project --python '>=3.10' --with pillow --with fonttools python3 <skill-dir>/scripts/overlay.py spec.json bands/
python3 <skill-dir>/scripts/assemble.py --video cut.mkv --out final.mp4 \
    --band bands/s1@0 --band bands/s2@10.2 --music song.wav
```

Take `--words-out` from the cut before the song; it moves starts whisper stretched into a pause.

`overlay.py` refuses a character its font cannot draw (Inter has no '✦'; use a pill's drawn `icon` instead) and anything under the bottom 600 px of a Short, where the title and buttons sit. `assemble.py` bounds every input, keeps the video's frame rate (`--band-fps` is the bands' own), sets the song 24 LU under the measured dialogue and brings the mix toward -14 LUFS; the peak limiter can leave it about 1 LU under (1.1 on Video 09), so raise `--lufs`.

Sung lyrics need local rendering, since Vids captions only speech. First mute every clip for one song-only export and take word times from it, then unmute (playwright.md step 27).

**Gate the final file:** `transcript_gate.py script.md final.mp4 [--version Short]`. It fails a word the song buried, a lost key term, or a stock line whisper invents over music. A word base.en fails counts as heard only when small.en hears its span exactly as written. Pass `--alias heff=Heph` for a name whisper always misspells. Hand the MP4 to the user on their Desktop, drafts included: the Vids preview shows the raw scenes, not your cut.

## 4. YouTube

`scripts/studio_upload.py` writes each YouTube Studio step for the Playwright MCP's `browser_run_code_unsafe` (pass the printed path as `filename`; it must sit inside the MCP's working folder). The steps by hand are playwright.md 46 to 55. The channel's id, handle and Google account go in the `## vids` section of the repo's `.claude/skill-context.md`. An .edu account is refused. Each step reads the handle in the avatar menu and changes nothing on a mismatch, since YouTube opens whichever account Google lists first and a reload drops `authuser`; comments go only on its videos.

```bash
python3 <skill-dir>/scripts/studio_upload.py upload.json check     # the Shorts already up
python3 <skill-dir>/scripts/studio_upload.py upload.json upload    # prints the Short's URL
python3 <skill-dir>/scripts/studio_upload.py upload.json comment --url URL
```

`upload.json` names the file, the visibility and the script, whose YouTube section fills the title, description and pinned comment once the script passes the lint. Settings are fixed: not made for kids, **AI use: Yes**, no paid promotion. A file the user has watched and approved goes straight to Public (`"approved_sha256"`: its `sha256sum`); any other goes up Unlisted for their phone check. `"new_channel": true` marks a channel with no Shorts. Only a Short (square or vertical, 3 minutes at most) goes up this way. The description says an AI avatar of the user narrates and the song is AI-generated.

## Rules that prevent slop

- Describe the clothes in every prompt, or the avatar renders shirtless.
- Anything in double quotes is spoken; on-screen text goes in single quotes.
- A prop must be shown arriving before it is used.
- State the framing (close-up, first-person POV, wide).
- Ask for each line to be said once; a repeated line is a retake.
- Check every take's frames as well as its words: hands, lettering and props drift.

## Driving the editor

[references/playwright.md](references/playwright.md) holds the verified click-level steps. The locators used most:

- `getByRole('button', { name: 'Generate an AI video clip' })`, then the panel's **Create** tab.
- The **Avatar** button, then **Me** and **Select** in the dialog. With an image ingredient attached, Avatar moves into **Add avatar or ingredients**.
- The panel's last textbox, whose name changes once ingredients are attached.
- `getByRole('button', { name: /Generation settings/ })`; the duration slider reports its value in `aria-valuetext`.
- `getByRole('button', { name: 'Zoom to fit timeline' })` before dragging or right-clicking scenes.
- Menus (File, Insert, Format) open in a frame: click their items by snapshot ref, not with a `[role=menu]` locator.
