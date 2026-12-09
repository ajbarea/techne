# Driving Google Vids from Playwright

Verified in live sessions. Where a step records one session's observation, it says so. Steps 39 to 45 come from making Video 09 (2026-12-07) and the YouTube Studio steps from uploading it (2026-12-08).

1. **Open** `docs.google.com/videos/?authuser=<personal email>`; with several Google accounts signed in, `authuser` picks the right one (one session got a 403 page without it), but it does not prove which account opened: confirm the name in the account menu. The user signs in first.
2. **New video:** Blank video. Set the canvas with the toolbar's Video size combobox: Landscape 16:9, Portrait 9:16 (a Short) or Square 1:1.
3. **AI clip:** right rail **AI Video** (accessible name `Generate an AI video clip`) > **Create**. The **Avatar** slot (next to Ingredients) opens the Avatars dialog: pick **Me** (Personal avatar, the user's digital twin) > **Select**. That inserts a real `Me` chip (`prompt-chip-wrapper`) at the start of the prompt.
4. **Prompt:** click the box, Ctrl+End, Shift+Enter (a new line after the chip), then type with real key presses. Never `fill()`: it replaces the box and deletes the chip. The newline lands a beat late, so the first letters can split off onto their own text node (waiting 500 ms after Shift+Enter prevents it): if they do, put the caret at the start of the second fragment and press Backspace, then confirm the box reads `Me` then your first word. Start the text with a space so the prompt does not read `@MeStands`.
5. **Clothes, always:** describe the outfit in words in every clip, or the twin renders shirtless. A clothing image as an ingredient also works.
6. **Settings:** the button under the prompt (`Generation settings: Omni, 720p, Landscape, 10 seconds`) opens model, resolution (720p or 1080p), aspect ratio radios (Landscape, Portrait) and a duration slider (arrow keys move 1 s, the cap is 15 s since Omni 1.2; read its value from `aria-valuetext`, since `aria-valuenow` is empty). Set orientation here, not in the prompt.
7. **Quotes:** anything in double quotes is spoken; on-screen text goes in single quotes.
8. **Continuity:** Extend cannot re-add the avatar. For the next clip, use Create with the Me chip and add a screenshot of the last clip as an **Ingredient** (up to 3 images).
9. Refs in the accessibility snapshot change on every render; locate by role and name (`getByRole('radio', { name: 'Portrait' })`, `getByRole('button', { name: '720p', description: 'Resolution' })`).
10. **The prompt box changes name:** with ingredients attached it reads "Specify how you want to use the ingredients…", and it collapses after a generation. A collapsed box ignores clicks and keys until its **Expand** button opens it. Locate it as the panel's last textbox, not by label.
11. **Next clip:** Create, Ctrl+A and Backspace in the box, **Remove avatar**, then **Add** > **Avatar** > **Me** > **Select** for a fresh chip (with an image ingredient attached, the Avatar slot moves into **Add avatar or ingredients**, a popover of four tiles: Avatar at the left, then Drive, Photos and Upload). Wait about half a second after Shift+Enter and the first-letter split does not happen.
12. **Continuity still:** download the clip (open its video URL in a new tab, which triggers a download), take the last frame with ffmpeg, crop off any baked caption, and upload it through **Add** > **Upload** (a Drive picker: its Upload tab, then Browse).
13. **Check a clip without playing it:** sample frames into a contact sheet with ffmpeg and transcribe the audio locally (faster-whisper `base.en`) to confirm the spoken lines word for word.
14. **Insert:** the first clip goes in with Insert; later clips offer **Insert in new scene**. Scenes can be dragged to reorder in the timeline. **Danger:** while a scene is selected, the take's button reads **Replace** and overwrites that scene with no prompt (12-07; Undo restored it). Press Escape or click the empty timeline before inserting, and check the canvas clip after (its md5 against the take you meant).
15. **Music:** right rail **Music** opens "Generate a song" (Lyria 3.5): describe genre and mood and paste lyrics; options are Duration (30s or Full) and an Instrumental toggle. Use it before any outside music tool. **Insert the result the moment it passes:** a song that was never inserted is gone after the browser closes or the page reloads, and Assets > Audio does not keep it (a full song was lost this way on 12-07).
16. **Mix:** select the song track, open **Sound**: set a fixed Volume with ducking Off (see step 20), and a 2 s fade out. To change a ducking radio, clicking its label text worked where clicking the radio did not. Then File > Download > MP4 and transcribe the mix: every spoken line must come through word for word.
17. **Hearing it:** the Playwright MCP browser starts with `--mute-audio`, so verify by transcript and let the user listen in their own browser or from the exported MP4.
18. **Retakes:** generate one take, check it, and retake until it passes, refining the prompt between takes. The check is a contact sheet at 2 fps, which catches the slop a transcript misses (props that never fully exist, a shot wider than asked, logo or lettering drift such as a jersey's two initials rendering as 'AI'), and `transcript_gate.py --segment`, which caught Video 09's 'because, because' take.
19. **Generated clips are temporary:** the AI panel's takes live in temp storage and are gone after a page reload; only clips inserted into the timeline persist. Insert (or download) every take worth keeping before leaving the page. After a reload the generation settings reset too (720p, 10 s), so set them again.
20. **Ducking pitfall:** marking clips **Narrative** lowers every other track for the whole time each clip plays, not only while someone speaks; with every clip narrative, the song stays buried whatever its volume. Usually leave ducking Off and set the song's fixed volume (80% put the song about 5 dB under the AI clips' dialogue, -25 vs -20 dB mean, with every line still transcribed).
21. **Export only what is saved:** wait for **Saved to Drive** before File > Download > MP4, or the export can be the previous version (two exports came out byte-identical after an unsaved change).
22. **Replacing a scene:** right-click the scene > Delete, then Insert > Upload (or File menu, or right-click > upload from computer) a downloaded take; uploading can add the clip twice, so check the timeline and delete the duplicate. Scenes reorder by drag, after **Zoom to fit timeline** (the magnifier with a square).
23. **Transitions:** the double-circle icon between scenes adds a transition with a length; it eats into each clip's generated time, so a fade can cut audio. Do not drag a clip past its generated length (it fills with blank frames).
24. **More tools:** text, images, shapes and animations insert from the right rail; names can be spoken without anyone shown (first-person POV puts the viewer in a person's place).
25. **Uploading from a script:** after `fileChooser.setFiles()` inside `browser_run_code_unsafe`, cancel the MCP's own pending file chooser (`browser_file_upload` with no paths). Answering it again uploads the file a second time.
26. **Volume is not linear:** on one clip, 60% measured 16 dB quieter than 100%, and 85% about 6 dB quieter. Set a level, export, measure `mean_volume` with ffmpeg, and adjust.
27. **Song lyrics as karaoke:** Vids captions transcribe speech, not singing. For on-screen lyrics, mute every clip for one export so only the song plays, take word times from a faster-whisper `word_timestamps` pass over it (the lyrics as `initial_prompt`), unmute, and draw the lyrics over the final export locally (Pillow frames piped to ffmpeg, words filling in as sung). A lyric scene of its own can also be rendered and uploaded into Vids.
28. **Trimming an audio track:** drag its right edge (the cursor turns to `ew-resize`) so it stops where the next track starts.
29. **Memory:** reload the Vids tab every few clips; one long session grew the tab to 4 GB. When the editor lags, close the browser and open it again: inserted work is saved in Drive. Under WSL, `memory=` in `.wslconfig` caps what the browser can use.
30. **The Shorts overlay:** on a phone, the channel row, title, AI badge and buttons cover roughly the bottom 30% of the frame, measured from a phone screenshot of an uploaded Short. Keep text drawn on a Short above about 600 px from the bottom of a 1920 px frame; guides that quote 288 to 300 px put it under the title.

## Animating a still (the Animate tab)

Verified in one session on 2026-11-18. The method for an idle loop is in [idle-loop.md](idle-loop.md).

31. **Tabs:** the AI Video panel has Create, Edit, Animate and Extend. **Animate** takes one start image (**Add image**) and a prompt. It has no last-frame slot, so a loop is cut from inside the take.
32. **Settings:** the model menu offers only Omni. Resolution is 720p or 1080p, aspect is Landscape or Portrait (no square, even on a Square canvas) and the duration slider showed 3 to 15 s on 2026-11-18 ([the help page](https://support.google.com/docs/answer/16143507) says 3 to 10 s for Animate). Close the settings popover before clicking **Add image**: while open, it intercepts the click.
33. **Upload through the Drive picker:** **Add image** opens a picker in an iframe whose URL contains `/picker/`. Its **Upload** tab has no `input[type=file]` until **Browse** is clicked. Register `page.waitForEvent('filechooser')`, click Browse, `setFiles()`, then cancel the MCP's own pending chooser (step 25).
34. **Takes:** one Generate makes one take, in one to two minutes for 6 s at 1080p. A take is 1920x1080 (or 1080x1920) H.264 at 24 fps with an exact frame count (6 s = 144 frames) and an AAC track even when the prompt says no music. A take can fail with "Something went wrong"; its **Try again** button re-queues it.
35. **Recreate** restores that take's image, prompt and settings, aspect included. With several takes in the panel, the first match is the oldest, so read the settings label before pressing Generate.
36. **Download a raw take:** read the panel video's `currentSrc` (`contribution-rt.usercontent.google.com`), open it in a new page, wait for the `download` event and `download.saveAs()` into a folder the MCP allows (it refuses others, such as a scratchpad). `require()` is not available inside `browser_run_code_unsafe`. Download each take as soon as it lands: the panel is temporary, and the MCP browser lost its tab twice in that session.
37. **Timeline export of a take:** File > Download re-encodes. On a Square canvas, a 16:9 take comes out 1080x1080 at 30 fps, letterboxed on white bars (picture rows 236 to 844). Use the raw take (step 36) for scoring and loop cuts.
38. **After a reload,** a start dialog (Landscape, Portrait, Square and entry tiles) can cover the editor; close it or pick **Blank vid** first.

## Session habits (Video 09, 2026-12-07)

39. **A full-size window:** `browser_resize` sets only the page viewport; the window stays 1280x720 and the page overflows it. Maximize the window over CDP inside `browser_run_code_unsafe` (`const cdp = await page.context().newCDPSession(page); const { windowId } = await cdp.send('Browser.getWindowForTarget'); await cdp.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'maximized' } });`), then `browser_resize` to the content size (1908x928 on a 1920x1080 screen). That viewport is short: the AI panel's prompt drawer collapses, so clip screenshots to the panel.
40. **Pull the song as a WAV:** the Music panel has no download button; it streams `contribution-rt.usercontent.google.com/download?...filename=music.wav` (find the URL in `browser_network_requests`). Fetch it inside the page, where the cookies are, and return it as base64 to `browser_evaluate` with its `filename` parameter, which writes the result to a file:

    ```js
    async () => {
      const r = await fetch(URL, { credentials: 'include' });
      const b = new Uint8Array(await r.arrayBuffer());
      let s = '';
      for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000));
      return btoa(s);
    }
    ```

    The file lands under the MCP's own root folder, not the shell's working directory, as a JSON string: decode it with `python3 -c "import base64, json, sys; sys.stdout.buffer.write(base64.b64decode(json.load(open(sys.argv[1]))))" saved.json > song.wav`. `browser_run_code_unsafe` cannot write it, since it has no `fs` or `require()`.
41. **No `require()` in `browser_run_code_unsafe`:** to hand it a file's text, inline the text as a JSON-encoded string literal.
42. **Menus live in a frame:** File, Insert, Format and their submenus render in a frame, so `[role=menu]` locators in `browser_run_code_unsafe` time out. Click menu items by their refs from `browser_snapshot`.
43. **Which take is new:** the panel lists takes oldest first, and the canvas `<video>` and copies of inserted clips sit in the same DOM (six `<video>` nodes once), so neither `srcs[0]` nor the last node is reliable. Record every `<video>` `src` before **Generate** and take the one that appears after; confirm a download by its md5 against the takes you already have.
44. **"Could not play media":** a fresh browser once showed this with blank scene thumbnails. A page reload fixed it, with nothing lost.
45. **Screenshots:** the Playwright MCP saves screenshots only under its allowed roots (it refused a scratchpad folder); save under the project and move them after.

## YouTube Studio (verified in one upload, 2026-12-08)

`scripts/studio_upload.py` runs these steps as three `browser_run_code_unsafe` calls (check, upload, comment); here they are by hand.

46. **Channel:** www.youtube.com and Studio open the account Google lists first, which can be another channel (on 12-08, the user's school account). Open Studio as `https://studio.youtube.com/channel/<channel id>?authuser=<email>` and a watch page with `&authuser=<email>`, then read the handle in the avatar menu (`#avatar-btn`; on youtube.com, `ytd-active-account-header-renderer`). A handle on the dashboard can be a commenter's. The channel id and email come from the `## vids` section of the repo's `.claude/skill-context.md`.
47. **Again after every navigation or reload:** `authuser` drops on a reload. One reload fell back to the other account, whose comment menu offered only "Report". Read the handle again before any action.
48. **One upload:** the Shorts list, `/videos/short` (rows `ytcp-video-row`), shows what is already up. Read it before uploading and after, to prove there is one copy; the step reads one page, so it refuses while the footer's next-page button (`ytcp-table-footer #navigate-after`, checked only on stand-in pages) is enabled.
49. **Upload:** Create > Upload videos > `#select-files-button`; answer the file chooser with `setFiles()`, then cancel the MCP's own pending chooser (step 25).
50. **Title and description:** `ytcp-uploads-dialog #title-textarea #textbox` and `#description-textarea #textbox` are rich-text boxes. Click one, press Control+A, then `keyboard.type` each line with Shift+Enter between lines, and read the text back.
51. **Settings:** force-click each `tp-yt-paper-radio-button[name=...]`: `VIDEO_MADE_FOR_KIDS_NOT_MFK`, `VIDEO_HAS_ALTERED_CONTENT_YES` (AI use: Yes) and `VIDEO_PAID_PRODUCT_PLACEMENT_NO`. Read each one's `aria-checked` back.
52. **Publish:** `#next-button` three times, the `PUBLIC` or `UNLISTED` radio, then `#done-button`. Wait for "Video published"; the dialog shows the Short's link.
53. **Which visibility:** a file the user has already watched and approved goes straight to Public. Unlisted, then the user's phone check, is for a file they have not seen. The script ties the approval to the file's sha256.
54. **Pinned comment:** on the watch page, first check the video is on the channel: `ytInitialPlayerResponse.videoDetails.channelId` must be its id (the page no longer carries `meta[itemprop=channelId]`, 12-08). Click `#simplebox-placeholder`, type into `#contenteditable-root` and press `#submit-button`. Pin it from the thread's `#action-menu button` > the menu item "Pin" > `yt-confirm-dialog-renderer:visible` `getByRole('button', { name: 'Pin' })`. A JS `element.click()` on `#confirm-button` silently did nothing. The thread then reads "Pinned by @<handle>" and its menu offers "Unpin".
55. **Copyright checks:** while YouTube is still checking, a popup can cover a button and swallow the click (12-07, over the edit page's **Save**). Wait for **Checks complete**.
