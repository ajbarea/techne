<!-- budget: 700 words -->
# What the Vids menus offer

A tour of the Vids editor's menus on 2026-12-07 (Video 09), with what each find is good for. It tells an agent which job Vids can do itself and which needs a local script. Vids changes often, so a menu missing here may be newer than the tour.

## Export and conversion (File menu)

- **Export to YouTube** uploads the export straight to a channel as Private ([Google, 2026-04-02](https://workspaceupdates.googleblog.com/2026/04/export-google-vids-directly-to-youtube.html)). It skips the download; the AI-use answer, the audience and the thumbnail are still set in YouTube Studio (playwright.md steps 46 to 55). For a Short with local overlays, upload the local final instead: Vids never sees those overlays.
- **Docs to video** turns a Doc, a PDF or a Word file into a summary video with script and narration ([Google, 2026-09-02](https://workspaceupdates.googleblog.com/2026/09/turn-google-docs-pdfs-and-word-files-into-video-summaries-in-Google-Vids.html)). It is a fast first draft of a script from a paper; the script still goes through `check_script.py` and the user's approval.
- **Slides to video**, **Download**, **Export to Drive** and **Version history** sit beside them. Version history is the way back from an overwrite such as an unnoticed Replace (playwright.md step 14).

## Insert menu

AI clip, avatar, voiceover, music, image, video and audio recording, Stock & web, Captions, Text, Shapes, Table, Chart, Templates and Video placeholder. Text, Shapes and Chart draw native overlays that Vids exports with the video; use them for a static label, and `overlay.py` for anything timed to words or animated beyond Vids' presets.

## Captions

The Captions panel offers **Word emphasis** presets (eight or more), which colour the word being said, applied to All scenes or the Current scene ([caption styling, 2026-09-30](https://workspaceupdates.googleblog.com/2026/09/customize-style-of-your-captions-in-Google-Vids.html)). Vids captions transcribe speech only, with its own spellings ('Heff' for a name the script spells Heph), and the default position is low in the frame, where a Short's title and channel row cover it. Raise them above the bottom 600 px of a 1920 px frame, or draw the captions locally with `overlay.py`, whose caption layer refuses that zone and takes its spellings from the script.

## Format and Scene menus

- **Animation** (Ctrl+Shift+M) applies to a selected object: a cheap way to move a native text box or shape without a local render.
- **Transition** (Ctrl+Alt+R) sets a scene's transition. A transition eats into both clips' generated time and can cut audio (playwright.md step 23).
- Scene **Styles** and **Background**.
- **Templates:** about 60 layouts (tutorial, explainer, research findings and others). Good for a talk-style video that needs no avatar.

## Hidden menus and limits

- A **Debug** menu sits in the menu bar. Nothing in this skill needs it; leave it alone.
- The AI panel shows no count of generations left. Google's help pages disagree on the monthly limit, so check the usage page before a long run and plan a retake or two per segment.
- A Vids project is a Drive file of type `application/vnd.google-apps.vid` (no 's'). The Vids home lists no trashed projects; find them with a Drive search for that type with `trashed=true`.
