<!-- budget: 1000 words -->
# Recording the user's own app

A video about one of the user's apps needs real footage of it, and you can record that footage yourself from a local run instead of asking the user for a screen recording. This page says what to shoot, how to record without taking the user's screen away, and how to check a take before it goes in the cut. It came out of the Streams video (talks `videos/07-streams-alpha/`, 2026-12-21). The user's own recording was two weeks old: it showed only five agents, and the app had changed since. A fresh take of the live app, recorded by the agent on a second monitor, fixed both in a few minutes.

## What to shoot

The opening shot shows the whole app as the user sees it: full screen, unzoomed, for a few seconds, before any close-up. A viewer who has never used the app needs that picture first. Without it, the close-ups read like an advertisement instead of a look at the real thing. Read each close-up against that wide view, and return to it when the narration claims something about the whole screen.

- **Live data, not demo fixtures.** Record the app on the user's real data at a busy moment. A demo mode proves only that the app draws its own examples.
- **The app's own views over crops.** When the app has zoom levels or view switches, click them during a take; a real zoom beats a crop scaled up in the edit. Record each view on its own too, so the edit can choose.
- **Short takes.** About 12 s for a still view and 20 s for a take with actions. Choose the opening view by what it tells a newcomer without narration, not by which one moves most.
- **Re-record when the app changed.** Footage older than the app's last visible change is stale, and on-screen counts the script quotes must come from the take you use.

## Recording without taking the user's screen

The user keeps working while you record, so the take comes from a screen they are not using. Windows will not let a background script bring a window to the front: `SetForegroundWindow` returns 0 and only flashes the taskbar button while the user's terminal has focus. So the user places the app, and you record where it is.

1. Ask the user to turn on a second monitor and put the app there, maximized, while they keep the terminal on the other one. With one monitor, ask them to minimize the terminal for the length of the take.
2. Read each monitor's position and size. On Windows (PowerShell): `Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Screen]::AllScreens`. A monitor left of the main one has a negative `X`, such as `-1920`. Take `-offset_x`, `-offset_y` and `-video_size` from its `Bounds`, then grab one still frame and look at it before recording.
3. Record that monitor only, with the cursor hidden:

```bash
ffmpeg.exe -f gdigrab -draw_mouse 0 -framerate 30 -offset_x -1920 -offset_y 0 \
    -video_size 1920x1080 -i desktop -t 12 -c:v libx264 -crf 16 -preset veryfast \
    -pix_fmt yuv420p 'C:\Users\<user>\Desktop\<video>\rec\take-1.mp4'
```

From WSL this needs a Windows ffmpeg, since a Linux one cannot see the Windows desktop: `winget install --id Gyan.FFmpeg -e`, then call `ffmpeg.exe` by its full path under `%LOCALAPPDATA%\Microsoft\WinGet\Packages\`. Write takes to a Windows folder on the user's machine, never into a public repo.

A browser-served app can be recorded with no screen at all: a Playwright context with `recordVideo` writes a .webm when the context closes. Set `size` to the viewport, since without it the video is the viewport scaled down to fit 800x800.

## Driving the app during a take

Some shots need a click during the take, such as a zoom button or a view switch. A scripted click moves the user's real cursor, and it activates the window it lands on, so the user's next keystrokes go there instead of to their terminal. Tell the user before a take with clicks, and keep each click on the app being recorded.

- **Open views through the app's own controls**, a button or an icon it offers, rather than forcing windows around.
- **An app can own several top-level windows**, and the process's `MainWindowHandle` may be the wrong one. List them by process id with `EnumWindows` and read their titles before acting on one.
- **Leave the user's own windows where they are.** A floating or always-on-top window has a place the user chose. If one moved by mistake, put it back with the app's own reset, never at a spot you picked.
- **Clicks:** `SetCursorPos`, then `SendInput` (or the older `mouse_event`) down and up. Move the cursor back where it was right after each click, so it opens no hover cards during the take.
- **Timing:** start a script that sleeps and clicks in the background, then record in the foreground for the take's length.
- **Never press keys into a menu you cannot see.** A context menu closes when focus leaves it, and keys sent after that reach the user's terminal.

## Checking a take without playback

Each take is checked from stills and filters before it goes in the cut, the same way the avatar takes are. These checks catch what the recorder cannot see: a hover card, a dialog, the cursor, or private text.

- `ffprobe` the duration.
- A contact sheet of the whole take, one frame every 2 s: `ffmpeg -i take.mp4 -vf "fps=1/2,scale=480:-2,tile=4x3" -frames:v 1 sheet.png`. The screen changes slowly, so this rate is enough to find a panel or dialog left open; size the tile to cover the take.
- `blackdetect` and `freezedetect` for black or stuck frames.
- **Private text:** an account handle, an email or a private repo name on screen gets a `drawbox` in the edit. Check the box on a sheet at 2 frames a second, since text that moves can slip out between sparser samples.
- **The taskbar:** a maximized window leaves the taskbar in frame (measure its band on a still: 32 px on the Streams takes). Crop it and pad back to 1920x1080, or crop to 16:9 and scale, so the picture is not stretched.
- When a moment you need lasts under a second, stretch it with `setpts` (3.64 times turned 1.1 s into a 4 s wide shot); moving content still reads as live.

Record each take's file name, source and what it shows in the script's insert table (one row per screen insert: file, source, crop, length), so the edit and the next session start from the same footage.
