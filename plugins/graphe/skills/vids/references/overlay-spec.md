<!-- budget: 900 words -->
# Overlay spec for `overlay.py`

`overlay.py` draws a video's animated overlays and word captions as transparent PNG frames, one folder per scene, and `assemble.py` lays them over the Vids export. This page is the spec format. It generalises the overlays of Video 09 (2026-12-07): a stamp, pills, a filling and crumbling meter, a token counter, sticky notes and karaoke captions, all timed to whisper word stamps. Ported to this format, 105 of 171 sampled frames of that video came out pixel-identical and 152 within 32 levels on every pixel; the rest differ where an exit fade now starts at `until` and in a caption's fade-in on frame 0.

## Top level

| Key | Default | Meaning |
|---|---|---|
| `fps` | 24 | The rate the bands are drawn at (a fraction such as 29.97 is kept); a raw Vids take is 24 fps, a File > Download 30. Pass the same value to `assemble.py --band-fps`; the output keeps the video's own rate |
| `size` | [1080, 1440] | The band's width and height |
| `frame` | [1080, 1920] | The video frame, for the Shorts safe-line check |
| `band_y` | 0 | Where the band's top sits in the frame |
| `safe_bottom` | 600 | Pixels at the bottom of a portrait frame that the Shorts title and buttons cover |
| `fonts` | required | Name to font file, relative to the spec; items use `sans` unless they name another |
| `scenes` | required | `name` (a folder name), `duration` in seconds, `items`, optional `captions` |

## Items

Every item has `kind`, `at` and `until` (scene seconds; the exit fade starts at `until`), and `y` (the item's centre within the band; a meter's top). Optional: `x` (centre, default the middle), `motion` (`pop`, `slap`, `slam`, `fade` or `none`), `rot` in degrees, `scale`, `font`, `size`, `weight` (a variable font's weight axis), and colours as `#rrggbb`, `#rrggbbaa` or a list of numbers.

| Kind | Needs | Extras |
|---|---|---|
| `pill` | `text` | `bg`, `fg`, `icon: "sparkle"` drawn as a shape |
| `stamp` | `text` | `fg`, `seed` for the ink speckle |
| `note` | `lines` | `bg`, `fg`, `reveal`: one time per word, so words appear as they are said |
| `counter` | `from`, `to` | `format` such as `"{n:,} tokens"`, `count: [t0, t1]`, `step` |
| `meter` | (none) | `cells`, `fill: [[t, 0..1], ...]`, `color` (else green to red), `blink`, `crumble_at` |

## Captions

`captions` takes `words` (a list of `[word, start, end]`, or the path of a `transcript_gate.py --words-out` file, whose spellings you then fix to the script's) and `y`. A words file from the whole cut runs on the video's clock: give each scene `offset`, its start in the cut, and it keeps the words that start inside the scene, moved to scene time. Optional: `font`, `size`, `weight`, `max_words` (5), `hold` (0.25 s after the phrase), `gap` (0.07 s, above 0.05), `highlight`, `fg`, `bg`, `allow_low`. A phrase ends at punctuation or at `max_words`. One word is lit, the latest that has started, so overlapping word stamps never light two. A phrase leaves the screen before the next one arrives.

## Checks before the first frame

The script refuses the spec, naming the item, when:

- the font has no glyph for a character (Inter has no '✦' U+2726, which rendered as a box in Video 09); a counter is checked for every digit;
- an item or a caption reaches into the bottom `safe_bottom` pixels of a portrait frame, unless it sets `allow_low` (Video 09's captions, centred at y 1290, reached 1339: 19 px into the zone); an item is measured at every visible frame of its entry, scaled and rotated (a slam starts at 2.2x);
- an item or a caption phrase runs past any edge of the band;
- the band does not fit the frame, a scene gives no frames or more than 9,999, a time falls outside its scene, a caption `offset` leaves no words, a caption gap would let phrases overlap, a `reveal` list does not match the words, or a key is missing.

A re-render removes only the scene folder's old frames past the new count (`NNNN.png`); every other file in the folder stays.

`overlay.py --check spec.json` runs only the checks.

## Example (Video 09, scene S3, trimmed)

```json
{
  "fps": 24, "size": [1080, 1440], "frame": [1080, 1920], "band_y": 0,
  "fonts": {"sans": "font/Inter.ttf", "marker": "font/PermanentMarker-Regular.ttf"},
  "scenes": [{
    "name": "s3", "duration": 11.4,
    "items": [
      {"kind": "counter", "from": 0, "to": 300000, "step": 1000, "format": "{n:,} tokens",
       "count": [1.66, 3.02], "at": 1.55, "until": 4.6, "y": 192},
      {"kind": "note", "font": "marker", "lines": ["START HERE"], "size": 92,
       "at": 5.02, "until": 8.7, "y": 222, "motion": "slap", "rot": -4}
    ],
    "captions": {"words": "cut-words.json", "offset": 24, "y": 1250, "weight": 800}
  }]
}
```

Render, then composite with each scene's start time on the video's clock:

```bash
uv run --no-project --python '>=3.10' --with pillow --with fonttools python3 overlay.py spec.json bands/
python3 assemble.py --video cut.mkv --out final.mp4 --band bands/s3@24 --music song.wav
```

Performance: Video 09's four scenes (1,013 frames at 1080x1440) rendered in 27 s with 109 MB peak memory; sprites that do not change are drawn once, and an empty frame is written from one encoded blank.
