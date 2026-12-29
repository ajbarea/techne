<!-- budget: 800 words -->
# Joining takes with `cut.py`

`cut.py` joins a video's takes into one cut: it trims each take on whole frames, reframes it, re-encodes the lot at one size and rate, and puts a 10 ms fade on the audio at every join so no cut clicks. Before it renders, it reports the silence at each join and each scene's start and length in the cut, the numbers an overlay spec's `offset` and `duration` take. It came out of Video 09's v3 recut (2026-12-08), whose v2 had a 1.81 s pause after 'context rot', 1.04 s of it a still face.

## The spec

```json
{"fps": 24, "size": [1080, 1920], "clips": [
 {"name": "s2", "src": "s2-take1.mp4", "in": 0, "out": 9.25},
 {"name": "s3", "src": "s3-take1.mp4", "in": 0.8333, "out": 11.25,
  "moves": [{"t": 8.6, "zoom": 1.044, "at": [29, 17]}, {"t": 10.2, "zoom": 1}]}]}
```

| Key | Meaning |
|---|---|
| `src` | the take, relative to the spec |
| `in`, `out` | the take's own seconds, rounded to the cut's frames (a take at another rate is resampled to `fps` first); `out` may not pass the take's end |
| `zoom`, `at` | a fixed punch-in (1 or more) and the crop's top-left corner in the take's pixels; centred without `at` |
| `moves` | a reframe that changes: keys of `t` (take seconds), `zoom` and `at`, eased between keys (smoothstep) and held outside them |

The script refuses a zoom under 1, a crop that leaves the take, keys that do not rise inside the clip, and an output over a take or the spec.

```bash
python3 cut.py --report cut.json      # the report only
python3 cut.py cut.json cut.mkv       # .mkv keeps the dialogue as PCM for assemble.py
```

## Reading the report

```
s2 | s3: tail 0.23 s + lead 0.21 s = gap 0.44 s
s3 | s4: tail 2.33 s + lead 0.17 s = gap 2.50 s  CHECK: gap over 0.6 s: dead air unless an action fills it
```

Speech is any run of 50 ms or more above -45 dBFS in the take's own audio, so a click does not count and a song is never in it. The tail is the silence after the outgoing take's last word, the lead the silence before the incoming take's first.

- **Lead over 0.3 s** flags a still face before the first word, which reads as a stall. Start a take about 0.15 s before its first word.
- **Gap over 0.6 s** flags dead air. A Shorts silence-removal guide targets 0.1 to 0.2 s after a cut and calls every pause over about 0.4 s a place a viewer swipes ([BlitzCut, 2026](https://blitzcutai.com/blog/how-to-remove-silence-youtube-shorts)). End a take about 0.2 s after its last word; Video 09 kept 0.44 s at a sentence break between scenes. Keep a longer gap only where an action fills it, and say which: Video 09 kept 1.62 s for a temple tap and 2.50 s for a note slapped on the monitor.

## Framing at a join

Takes of one set come out with the face at different sizes and places, and a cut between two framings that differ only a little reads as a jump cut. Editors hide one with B-roll or a second angle ([Videomaker](https://www.videomaker.com/how-to/editing/editing-technique/fixing-the-jump-cut-a-guide-to-common-editing-problems/)) or by alternating a slight zoom with the base framing ([BlitzCut](https://blitzcutai.com/blog/how-to-remove-silence-youtube-shorts)). With one avatar take per scene there is no second angle, so `cut.py` does the zoom, and matches the face at the cut rather than adding a new size.

Measure, do not guess: the median face box of the last and first eight frames on each side (OpenCV's frontal Haar cascade is enough; pin `opencv-python-headless<4.13`, whose 4.13 wheel left `CascadeClassifier` out), and a background feature match to see whether the camera or only the person moved. In Video 09 the set matched to 0.2 percent while S3's face was 4.4 percent smaller, so S3 opens at `zoom` 1.044 with `at` placing its face on S2's, then eases to 1 during the turn to the monitor, where the motion hides the move, and so meets S4's first frame. Ending S3 earlier would have cut while the face was still sliding back to centre, 77 px from where S4 opens.

A moving reframe runs through ffmpeg's zoompan on a copy three times the output's size, since zoompan crops at whole pixels: a step is then a third of an output pixel. Phase correlation on Video 09's background measured a smooth 0 to 0.5 px per frame drift with no judder. A fixed zoom is a plain crop. The take must have the output's shape (within 1%), or the script refuses it rather than stretch it; a take with no audio gets silence of its length.

Performance, measured on Video 09's four 12 s takes: the report reads only the audio (0.96 s); the render is one ffmpeg pass (40.9 s, 846 MB peak, most of it the moving clip's upscaled copy).
