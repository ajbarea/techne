"""Write the YouTube Studio step to run with the Playwright MCP: check, upload, or pin a comment.

Usage:
  python3 studio_upload.py upload.json check            list the Shorts; count copies of the title
  python3 studio_upload.py upload.json upload           upload, fill in, publish; print the URL
  python3 studio_upload.py upload.json comment --url U  post and pin the comment on video U
  [--out FILE]  where to write the step (default: upload.<step>.js beside upload.json)
  [--context FILE]  the skill-context.md naming the channel (default: the nearest
                    .claude/skill-context.md above upload.json, then above the working directory)

Then run it with the MCP's browser_run_code_unsafe and `filename` set to the printed path, which
must sit inside the MCP's workspace folder (its working directory). Every step opens its page with
?authuser=, reads the channel handle from the avatar menu and changes nothing on a mismatch.

upload.json (paths relative to it):
  {"file": "final.mp4", "visibility": "UNLISTED", "approved_sha256": "",
   "script": "script.md", "version": "Short",
   "title": "...", "description": "...", "comment": "..."}

channel          only from the `## vids` section of the repo's .claude/skill-context.md
                 (youtube_channel_id, youtube_handle, google_account); a "channel" in upload.json
                 must match it. A school account (an .edu address) is refused.
visibility       UNLISTED, or PUBLIC once the user has watched this exact file and said so:
                 "approved_sha256" is then the sha256 of the file they watched (sha256sum FILE),
                 so a re-render needs approving again; the step uploads a copy made and checked
                 now (FILE.approved-<sha>.mp4), so a later re-render cannot go up in its place
new_channel      true when the channel has no Shorts yet: an empty Shorts list then reads as none
                 rather than as a list still loading
allow_duplicate  true to upload although the title is already on the channel
script           the video's script (name it for every upload: without one nothing is linted):
                 it must pass check_script.py, and its '## YouTube' section
                 is the one source of title, description and comment: upload.json may leave
                 them out or repeat them, never change them
Settings are fixed: not made for kids, AI use (altered or synthetic content) Yes, no paid promotion.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
TEMPLATE = HERE / "studio_upload.js"
PLACEHOLDER = "/*CONFIG*/ null"
#: YouTube's limits (Data API videos resource): a title of 100 characters, a description of
#: 5,000, neither with '<' or '>'; a comment of 10,000.
TITLE_MAX, DESCRIPTION_MAX, COMMENT_MAX = 100, 5000, 10000
RADIOS = (
    "VIDEO_MADE_FOR_KIDS_NOT_MFK",
    "VIDEO_HAS_ALTERED_CONTENT_YES",
    "VIDEO_PAID_PRODUCT_PLACEMENT_NO",
)
CHANNEL_ID = re.compile(r"UC[\w-]{22}")
HANDLE = re.compile(r"@[\w.-]{3,30}")
STEPS = ("check", "upload", "comment")
#: The `## vids` keys, in the order of the channel's id, handle and account.
CONTEXT_KEYS = ("youtube_channel_id", "youtube_handle", "google_account")
SHA256 = re.compile(r"[0-9a-f]{64}")
#: A Short is square or vertical and three minutes at most (YouTube's rule); the steps
#: read the Shorts list, so anything else is uploaded by hand.
SHORT_MAX_S = 180


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"vids_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up here
    spec.loader.exec_module(module)
    return module


def from_script(path: pathlib.Path, version: str | None) -> dict[str, str]:
    """Title, description and comment from the script's '## YouTube' section for the cut VERSION
    names (check_script's resolver, the one the transcript gate uses); a ValueError when the
    script fails the lint, whose Names rule checks every cut against its own overlays and the
    section that goes up with it."""
    lint = _sibling("check_script")
    try:
        text = lint.checked(path.read_text(encoding="utf-8"))
    except ValueError as err:
        raise ValueError(f"{path}: {err}") from None
    try:
        cut = lint.resolve_version(text, version or None)
        section = lint.youtube_section(text, cut)
    except ValueError as err:
        raise ValueError(f'{path}: {err}; "version" names the cut to upload') from None
    fields = (("title", "title"), ("description", "description"), ("comment", "pinned comment"))
    out = {key: section[field] for key, field in fields if section.get(field)}
    if not out:
        named = [c for c in lint.versions(text) if c]
        heading = lint.metadata_heading(cut or "", named)  # one the lint accepts for CUT
        raise ValueError(
            f"{path}: no metadata fields found for {cut or 'this script'} "
            f"(expected {heading} with Title, Description, or Pinned comment)"
        )
    return out


def media_path(spec_path: pathlib.Path, spec: dict) -> pathlib.Path:
    """The video upload.json names, resolved: the one path the frozen copies are named from and
    written beside, so the guard and the writer always agree."""
    return (spec_path.parent / str(spec.get("file", ""))).resolve()


def approval(spec: dict) -> str:
    """upload.json's approved_sha256, lower-cased, or '' when it is not a sha256."""
    value = spec.get("approved_sha256")
    value = value.strip().casefold() if isinstance(value, str) else ""
    return value if SHA256.fullmatch(value) else ""


def protected(spec_path: pathlib.Path, spec: dict, context: pathlib.Path) -> list[pathlib.Path]:
    """Every file a step reads or writes, for every step: upload.json, the skill-context, the
    script, and the named video and its frozen copies (this one's and earlier ones)."""
    base = spec_path.parent
    files = [spec_path, context]  # outpath.refusal adds the scripts folder itself
    if spec.get("script"):
        files.append(base / str(spec["script"]))
    if spec.get("file"):
        media = media_path(spec_path, spec)
        files.append(media)
        if approval(spec):
            files.append(frozen_name(media, approval(spec)))
        earlier = f"{glob.escape(media.stem)}.approved-*{glob.escape(media.suffix)}"
        files += sorted(media.parent.glob(earlier))  # earlier ones
    return files


def frozen_name(media: pathlib.Path, approved: str) -> pathlib.Path:
    return media.with_name(f"{media.stem}.approved-{approved[:12]}{media.suffix}")


def find_context(start: pathlib.Path) -> pathlib.Path | None:
    """The nearest .claude/skill-context.md in START or a folder above it."""
    for folder in (start.resolve(), *start.resolve().parents):
        found = folder / ".claude" / "skill-context.md"
        if found.is_file():
            return found
    return None


def context_channel(path: pathlib.Path) -> dict[str, str]:
    """The channel the `## vids` section of PATH names, as {id, handle, account}."""
    values: dict[str, str] = {}
    inside = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("## "):
            inside = raw[3:].strip() == "vids"
            continue
        m = re.match(r"^\s*[-*]?\s*([a-z_]+)\s*:\s*(.*)$", raw) if inside else None
        if m and m.group(1) in CONTEXT_KEYS:
            if m.group(1) in values:
                raise ValueError(f"{path}: ## vids names {m.group(1)} twice")
            value = re.sub(r"\s+#.*$", "", m.group(2)).strip().strip("`\"'")
            values[m.group(1)] = value
    missing = [k for k in CONTEXT_KEYS if not values.get(k)]
    if missing:
        raise ValueError(f"{path}: the ## vids section lacks {', '.join(missing)}")
    id_, handle, account = (values[k] for k in CONTEXT_KEYS)
    return {"id": id_, "handle": handle, "account": account}


def sha256_of(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def frozen_copy(media: pathlib.Path, approved: str) -> pathlib.Path:
    """A copy of MEDIA beside it, named by APPROVED and holding exactly those bytes, for the step
    to upload: a re-render of MEDIA after the step is written cannot reach it. A ValueError when
    the copy's sha256 is not APPROVED."""
    frozen = frozen_name(media, approved)
    part = frozen.with_name(frozen.name + ".part")
    shutil.copyfile(media, part)
    if sha256_of(part) != approved:
        part.unlink()
        raise ValueError(
            f"PUBLIC: {media.name} is not the file the user approved (approved_sha256 differs); "
            "a re-render needs their approval again, or upload UNLISTED"
        )
    os.replace(part, frozen)
    return frozen


def check_short(media: pathlib.Path) -> None:
    """A ValueError unless ffprobe reads MEDIA as a Short: square or vertical, SHORT_MAX_S long
    at most."""
    entries = "stream=width,height:stream_side_data=rotation:format=duration"
    try:
        info = _sibling("assemble").ffprobe(
            media, "-select_streams", "v:0", "-show_entries", entries
        )
    except FileNotFoundError:
        raise ValueError("ffprobe (ffmpeg) is needed to check the file is a Short") from None
    stream = (info.get("streams") or [{}])[0]
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    turns = [abs(int(float(d.get("rotation", 0)))) for d in stream.get("side_data_list") or []]
    if 90 in turns or 270 in turns:  # a phone's portrait video is stored on its side
        width, height = height, width
    try:
        seconds = float(info.get("format", {}).get("duration") or 0)
    except ValueError:
        seconds = 0.0
    if not width or not height or not seconds > 0:
        raise ValueError(f"{media.name}: ffprobe finds no video stream or no length")
    if width > height or seconds > SHORT_MAX_S:
        raise ValueError(
            f"{media.name} is {width}x{height}, {seconds:.0f} s: not a Short (square or vertical, "
            f"{SHORT_MAX_S} s at most); these steps read the Shorts list, so upload it by hand"
        )


def config(
    spec_path: pathlib.Path,
    step: str,
    url: str | None,
    context: pathlib.Path | None = None,
    out_path: pathlib.Path | None = None,
) -> dict:
    """The validated config the step runs with; a ValueError names the first problem. OUT_PATH,
    the file the step will be written to, is refused before any work when it is a file this
    script reads or writes (outpath.py's rule), whatever the step."""
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError("upload.json must be a JSON object")
    base = spec_path.parent
    for key in ("script", "version"):
        if spec.get(key) is not None and not isinstance(spec[key], str):
            raise ValueError(f'"{key}" must be text, not {spec[key]!r}')
    if spec.get("script"):
        filled = from_script(base / spec["script"], spec.get("version"))
        for key in ("title", "description", "comment"):  # the script is the one source: the lint
            given = spec.get(key)  # checked its text, so a different one here would go up unchecked
            if given not in (None, "") and given != filled.get(key):
                how = "differs from" if filled.get(key) else "is missing from"
                raise ValueError(
                    f"upload.json's \"{key}\" {how} the script's YouTube section; write it in "
                    "the script, which the lint checks, and leave it out of upload.json"
                )
        spec = {**filled, **{k: v for k, v in spec.items() if v not in (None, "")}}
    for key in ("title", "description", "comment", "file"):
        if spec.get(key) is not None and not isinstance(spec[key], str):
            raise ValueError(f'"{key}" must be text, not {spec[key]!r}')
    context = context or find_context(base) or find_context(pathlib.Path.cwd())
    if context is None:
        raise ValueError("no .claude/skill-context.md above upload.json: add a ## vids section")
    if out_path is not None:
        why = _sibling("outpath").refusal(out_path, protected(spec_path, spec, context))
        if why:
            raise ValueError(f"--out {out_path} {why}")
    channel = context_channel(context)
    given = spec.get("channel")
    if given is not None and given != channel:
        where = f"## vids names in {context}"
        raise ValueError(f"upload.json's channel {given!r} is not the one {where}")
    cid, handle, account = channel["id"], channel["handle"], channel["account"]
    if not CHANNEL_ID.fullmatch(cid):
        raise ValueError(f"channel id {cid!r} is not a YouTube channel id (UC and 22 more)")
    if not HANDLE.fullmatch(handle):
        raise ValueError(f"channel handle {handle!r} must read @name")
    user, _, domain = account.rpartition("@")
    if not user or "." not in domain:
        raise ValueError(f"channel account {account!r} must be the Google account's email")
    if "edu" in domain.casefold().split("."):
        raise ValueError(f"channel account {account!r} is a school account: use the personal one")
    out = {"step": step, "channel": {"id": cid, "handle": handle, "account": account}}
    out["title"] = spec.get("title") or ""  # text, or absent (null counts as absent)
    out["new_channel"] = spec.get("new_channel") is True
    out["allow_duplicate"] = spec.get("allow_duplicate") is True
    if step in ("check", "upload"):
        title = out["title"]
        if not title.strip() or len(title) > TITLE_MAX or any(c in title for c in "<>\r\n"):
            raise ValueError(
                f"title must be 1 to {TITLE_MAX} characters on one line, with no < or >"
            )
    if step == "upload":
        description = spec.get("description") or ""
        if not description.strip():
            raise ValueError(
                "no description: the script's YouTube section needs a **Description:** field "
                "(it explains each name and says an AI avatar narrates)"
            )
        if len(description) > DESCRIPTION_MAX or "<" in description or ">" in description:
            raise ValueError(f"description must be {DESCRIPTION_MAX} characters or fewer, no < >")
        media = media_path(spec_path, spec)
        if not spec.get("file") or not media.is_file():
            raise ValueError(f"file {media} is not a file")
        visibility = str(spec.get("visibility", "UNLISTED")).upper()
        if visibility not in ("UNLISTED", "PUBLIC"):
            raise ValueError("visibility must be UNLISTED or PUBLIC")
        if visibility == "PUBLIC":
            approved = approval(spec)
            if not approved:
                raise ValueError(
                    'PUBLIC needs "approved_sha256": the sha256 of the file the user watched and '
                    "approved; otherwise upload UNLISTED for their phone check"
                )
            frozen = frozen_copy(media, approved)
            try:
                check_short(frozen)
            except ValueError:
                frozen.unlink()
                raise
            media = frozen
        else:
            check_short(media)
        out.update(
            description=description,
            file=str(media),
            visibility=visibility,
            radios=list(RADIOS),
        )
    if step == "comment":
        comment = spec.get("comment") or ""
        if not 0 < len(comment) <= COMMENT_MAX:
            raise ValueError(f"comment must be 1 to {COMMENT_MAX} characters")
        out["url"] = url or str(spec.get("url", ""))
        if not re.search(r"(?:shorts/|v=|youtu\.be/)[\w-]{6,}", out["url"]):
            raise ValueError("comment needs the video's URL (--url, as the upload step printed)")
        out["comment"] = comment
    return out


def render(cfg: dict) -> str:
    """The template with CFG written in, ready for browser_run_code_unsafe."""
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        raise ValueError(f"{TEMPLATE}: the config placeholder is missing")
    return template.replace(PLACEHOLDER, json.dumps(cfg, ensure_ascii=True, indent=1))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="studio_upload.py", description=__doc__.splitlines()[0])
    ap.add_argument("spec", type=pathlib.Path)
    ap.add_argument("step", choices=STEPS)
    ap.add_argument("--url")
    ap.add_argument("--out", type=pathlib.Path)
    ap.add_argument("--context", type=pathlib.Path)
    args = ap.parse_args(argv)
    out = args.out or args.spec.with_name(f"{args.spec.stem}.{args.step}.js")
    try:
        cfg = config(args.spec, args.step, args.url, args.context, out)
        out.write_text(render(cfg), encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError) as err:
        print(f"{args.spec}: {err}", file=sys.stderr)
        return 2
    print(f"{out.resolve()}")
    print(f"run: browser_run_code_unsafe with filename={out.resolve()}")
    if args.step == "upload":
        print("then cancel the MCP's own file chooser: browser_file_upload with no paths")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
