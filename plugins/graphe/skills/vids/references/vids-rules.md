<!-- budget: 1200 words -->
# Google Vids writing rules

Every Vids script follows these rules. They come from live Vids sessions and the scripts made in them. The skill's `scripts/check_script.py` enforces the ones a script can check.

## Why the rules exist

Vids makes each clip with Gemini Omni from that clip's prompt alone, and an Omni clip is 15 seconds at most since [Gemini Omni 1.2 Flash, Nov 5 2026](https://the-decoder.com/googles-gemini-omni-1-2-flash-stretches-ai-video-clips-to-15-seconds-and-cuts-pricing-by-30-percent/) (10 seconds before, [Opus Clip's Gemini Omni guide](https://www.opus.pro/blog/how-to-use-gemini-omni-beginners-guide); live sessions agree). Whatever a prompt leaves out, Vids makes up, and the made-up parts read as AI slop. Anything inside double quotes is spoken aloud.

## The rules

1. **One segment is one clip, 15 seconds or less.** Aim for 12 to 15. Head each one `### Segment N (m:ss – m:ss): Title`; a Short's segments are `S1`, `S2`, and so on.
2. **The spoken line fits its clip, with a second to spare.** At about 150 words a minute, a 15-second clip holds 35 words once a second is left for pauses and the cut. The lint times every line at that rate and counts a number by its digits ('2025' takes two words' time).
3. **Every segment states five fields, in full:**
   - `Environment & Lighting`: the set, the light, the camera and the framing (16:9 or 9:16); see [Describe the scene](#describe-the-scene).
   - `Avatar (Wardrobe & Physicality)`: the outfit, the posture and each gesture with its time ('At 0:14, points to the upper right'). Times run on the video's clock, so the lint can check them against the segment; every generated clip starts at 0:00, so paste the prompt `check_script.py --prompt` prints, which makes them clip-relative.
   - `Visual Overlay`: every card, label, chart or animation, or 'None'. It is drawn after the take, so `--prompt` leaves it out and no gesture may depend on Vids drawing it.
   - `Spoken Script`: the words, in double quotes.
   - `Vocal Direction`: pace, tone, stress, pauses and how to say any hard word.
4. **No pointers to other segments.** Each clip is generated alone, so 'same as Segment 1' tells Vids nothing. Name a look, or restate the set and the outfit word for word.
5. **Double quotes go only around the spoken words.** One quoted span per segment, because every quoted span is voiced, a repeat included. On-screen text, labels and directions take single quotes; code takes backticks, and code shown on screen uses single-quoted strings.
6. **No directions inside the spoken quotes.** Write a pause as '...' in the line; put '[smiles]', '[0.6 s pause]' and the like in `Vocal Direction`.
7. **Keep the look the same.** Describe each outfit and set once in the header as a look, one line each, ending in a full stop: `- **{desk}:** A tidy oak desk at night…`. Write `{desk}` in the set or avatar field of each segment that uses it, as a sentence of its own, and `--prompt` writes it out word for word. An outfit may change freely when the story wants it; give it its own look.
8. **Any voice, any cast.** The narrator is the user's avatar, so a script may use any voice, or several characters played by the avatar. Name each character's wardrobe, set and voice in the header, and start each segment's avatar field with its character.
9. **Plain language.** Most sentences 20 words or fewer, about an 8th to 10th grade reading level. Name a field term once and explain it in the same line.
10. **Explain every name a viewer cannot look up.** A coined or in-house name (a tool, an agent, a nickname) goes on the header's `Names:` line, and the YouTube description or an overlay says what it is: 'Heph, my orchestrator (short for Hephaestus)'. Public names go on `Known names:`.
11. **Every fact traces to its source.** List the sources at the top of the file, with the segments each one backs. Sources are never voiced.
12. **Where a talk deck exists, the narration comes from the deck's speaker notes** (`graphe:slides`), so the video and the talk say the same thing.
13. **Shorts:** 45 to 50 seconds, the hook in the first 3, the face and a question at the end, and a last line and set that loop back into the first.
14. **Show the strengths.** Say what the work does and why it helps. Leave out bugs, limits and apologies nobody asked about, in the narration, the description and the pinned comment. Every claim still traces to a source, and the AI disclosure stays.
15. **Long versions:** 2 to 4 minutes, 16:9, with chapters in the description: the first at 00:00, at least three, each 10 seconds or longer ([YouTube's chapter rules](https://support.google.com/youtube/answer/9884579)).

## Describe the scene

Vids invents whatever the prompt leaves out, so a full description saves retakes. Google's [Omni prompt guide](https://deepmind.google/models/gemini-omni/prompt-guide/) says more detail gives more control. Cover each of these once, in concrete nouns, inside the set and avatar fields:

- **Place:** the room, the time of day, the surfaces and three to five named objects, with where each one sits. Name any prop a gesture uses; a real one looks better than an empty hand miming it.
- **Light:** each source, its side and its color ('a warm brass lamp on the left lights the face').
- **Camera:** the framing, the height, and 'locked off' or one named move.
- **Screens and signs:** what they show without words ('slow amber ribbons, out of focus'), since lettering drifts.
- **Clothes:** fabric, color, fit and 'no logos'.
- **Action:** one or two timed gestures in a clip; several events in one short clip come out muddled.
- **Sound:** the room's own sound ('a faint fan hum'). `--prompt` already asks for no music and no scene cuts.

## A script file holds

1. The header (everything before the first `## ` heading): title, mode, formats and lengths, tone, the looks, the sources, and three lists in one shape, single-quoted entries separated by commas (curly quotes and a final period are fine): `Key terms: 'context rot', 'START HERE'` names the words the video teaches, which `transcript_gate.py` requires wherever the lines it checks say them; `Names: 'Heph'` names each coined or in-house name it says; `Known names: 'Claude Code'` names public ones. The lint refuses a list in any other shape (a table row, an HTML comment, `Key words:`), a list outside the header, and an entry no spoken line says, so nothing is dropped unread.
2. `## Long version` and `## Short`, each a run of segments numbered 1, 2, 3 in order. Numbering restarts only under a new `## ` heading, and the lint refuses a repeated number or a version name used twice.
3. The audio prompt: Vids' Music panel makes a 30-second clip or a full song; a full song trimmed to the cut avoids a loop seam.
4. The transitions and SFX schedule: each cut's sound, half before the cut and half after, 0.5 to 1.2 seconds.
5. The YouTube metadata for each cut, under a `## YouTube metadata (Short)` heading that names its cut in parentheses, as `--version` does (`(Long)` names `Long version`); a plain `## YouTube metadata` serves every cut without its own section. As bullets: `- **Title:**`, `- **Description:**` (it may run on over indented lines), `- **Pinned comment:**`, then tags. The description carries chapters, sources, the AI-avatar disclosure and what each name on `Names:` is; `studio_upload.py` reads all three fields from here.
6. The assets: the avatar, each overlay to make, and the audio.

## Pre-flight, before recording

- [ ] The skill's `scripts/check_script.py` passes on the script.
- [ ] Every overlay is listed under Assets, and none shows a private repository, account, email or key.
- [ ] Each fact matches a source at the top; nothing comes from a paper in review or an unpublished result.
- [ ] The outfit and sets read the same in every segment.
- [ ] Hard words have a pronunciation in `Vocal Direction`.
- [ ] Enough Vids generations are left this month for every segment, plus retakes.
- [ ] The description says an AI avatar of the user narrates, and **AI use: Yes** is set in YouTube Studio on upload.

## The lint

```
python3 SKILL_DIR/scripts/check_script.py path/script.md       # one script
python3 SKILL_DIR/scripts/check_script.py path/a.md path/b.md  # several
# SKILL_DIR is the folder holding the graphe:vids SKILL.md
```

It prints `path:line: problem` for a heading that looks like a segment but does not parse, and for each segment with a missing field, a double quote outside the spoken line, more than one quoted span, a [direction] inside the quotes, a pointer to another segment, a gesture time outside the segment, a gap or overlap with the segment before, or a clip or spoken line that does not fit in 15 seconds. It also refuses a header list (Key terms, Names, Known names) that is not in its one form or not in the header, an entry no spoken line says, a capitalised mid-clause spoken word on no list ('I', 'OK', 'AI', a lone acronym of up to three capitals, days and months pass), a name on `Names:` that no YouTube `**Description:**` field (every one, when there are several) or overlay says, a `## YouTube` section that names no single cut, gives an uploaded field twice, holds a `###` block or leaves a line or link unindented under a field, two sections for one cut, segment numbers that do not run 1, 2, 3 within a `## ` version, a segment under no version heading once a script has versions, and a version name used twice. A look is refused when it is undefined, unused, defined twice, malformed, outside the header, wrapped over two lines, used mid-sentence, or holds a double quote, a gesture time, a brace or a pointer. Any other brace in a field Vids reads is refused too. So is a paragraph in a segment that belongs to no field, unless it is an unindented note in italics with a blank line above it (`*Screen insert A: …*`), which stays out of the prompt, as HTML comments do. A sixth field, such as `Camera`, and a second copy of a field are refused. It exits 1 when any script has a problem, so a script repo can run it in CI. `--prompt` and `transcript_gate.py` refuse a script the lint refuses, before any generation or transcription, except for the Names rule, which only the upload enforces.

`check_script.py --prompt S2 path/script.md` prints segment S2 as one paste-ready prompt: its looks written out, every 'At m:ss' in the avatar field made clip-relative, and lines asking for one continuous shot, a picture with no added text and no music in place of the overlay. It refuses a script that fails the lint. A script with a `## Long version` and a `## Short` restarts its segment numbers in each, so `--prompt` and `transcript_gate.py` then need `--version Short` (or `Long`).
