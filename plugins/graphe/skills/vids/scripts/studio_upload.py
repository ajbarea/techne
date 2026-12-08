"""Write the YouTube Studio step to run with the Playwright MCP: check, upload, or pin a comment.

Usage:
  python3 studio_upload.py upload.json check            list the Shorts; count copies of the title
  python3 studio_upload.py upload.json upload           upload, fill in, publish; print the URL
  python3 studio_upload.py upload.json comment --url U  post and pin the comment on video U
  [--out FILE]  where to write the step (default: upload.<step>.js beside upload.json)

Then run it with the MCP's browser_run_code and `filename` set to the printed path, which must sit
inside the MCP's workspace folder (its working directory). Every step opens its page with
?authuser=, reads the channel handle from the avatar menu and changes nothing on a mismatch.

upload.json (paths relative to it):
  {"channel": {"id": "UC...", "handle": "@name", "account": "you@example.com"},
   "file": "final.mp4", "visibility": "UNLISTED", "approved": false,
   "script": "script.md", "version": "Short",
   "title": "...", "description": "...", "comment": "..."}

channel      from the `## vids` section of the repo's .claude/skill-context.md
visibility   UNLISTED, or PUBLIC once the user has watched this exact file and said so
             ("approved": true)
script       the video's script: it must pass check_script.py, and its '## YouTube' section fills
             any of title, description and comment the JSON leaves out
Settings are fixed: not made for kids, AI use (altered or synthetic content) Yes, no paid promotion.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import re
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


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"vids_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up here
    spec.loader.exec_module(module)
    return module


def from_script(path: pathlib.Path, version: str | None) -> dict[str, str]:
    """Title, description and comment from the script's '## YouTube' section (the one naming
    VERSION when there are several); a ValueError when the script fails the lint."""
    lint = _sibling("check_script")
    text = lint.checked(path.read_text(encoding="utf-8"))
    sections = lint.youtube_sections(text)
    if version and len(sections) > 1:
        sections = [s for s in sections if version.casefold() in s["heading"].casefold()]
    if len(sections) != 1:
        found = f"{len(sections)} '## YouTube' sections"
        raise ValueError(f'{path}: {found}; name one with "version" or give the fields')
    s = sections[0]
    return {k: s[f] for k, f in (("title", "title"), ("description", "description"),
                                 ("comment", "pinned comment")) if s.get(f)}  # fmt: skip


def config(spec_path: pathlib.Path, step: str, url: str | None) -> dict:
    """The validated config the step runs with; a ValueError names the first problem."""
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError("upload.json must be a JSON object")
    base = spec_path.parent
    if spec.get("script"):
        filled = from_script(base / spec["script"], spec.get("version"))
        spec = {**filled, **{k: v for k, v in spec.items() if v not in (None, "")}}
    channel = spec.get("channel")
    if not isinstance(channel, dict):
        raise ValueError("no channel: copy id, handle and account from ## vids in skill-context.md")
    cid, handle, account = (str(channel.get(k, "")) for k in ("id", "handle", "account"))
    if not CHANNEL_ID.fullmatch(cid):
        raise ValueError(f"channel id {cid!r} is not a YouTube channel id (UC and 22 more)")
    if not HANDLE.fullmatch(handle):
        raise ValueError(f"channel handle {handle!r} must read @name")
    if "@" not in account:
        raise ValueError(f"channel account {account!r} must be the Google account's email")
    out = {"step": step, "channel": {"id": cid, "handle": handle, "account": account}}
    out["title"] = str(spec.get("title", ""))
    out["allow_duplicate"] = spec.get("allow_duplicate") is True
    if step in ("check", "upload"):
        title = out["title"]
        if not 0 < len(title) <= TITLE_MAX or "<" in title or ">" in title:
            raise ValueError(f"title must be 1 to {TITLE_MAX} characters with no < or >")
    if step == "upload":
        description = str(spec.get("description", ""))
        if len(description) > DESCRIPTION_MAX or "<" in description or ">" in description:
            raise ValueError(f"description must be {DESCRIPTION_MAX} characters or fewer, no < >")
        media = (base / str(spec.get("file", ""))).resolve()
        if not spec.get("file") or not media.is_file():
            raise ValueError(f"file {media} is not a file")
        visibility = str(spec.get("visibility", "UNLISTED")).upper()
        if visibility not in ("UNLISTED", "PUBLIC"):
            raise ValueError("visibility must be UNLISTED or PUBLIC")
        if visibility == "PUBLIC" and spec.get("approved") is not True:
            raise ValueError(
                'PUBLIC needs "approved": true, set once the user has watched this exact file '
                "and approved it; otherwise upload UNLISTED for their phone check"
            )
        out.update(
            description=description,
            file=str(media),
            visibility=visibility,
            radios=list(RADIOS),
        )
    if step == "comment":
        comment = str(spec.get("comment", ""))
        if not 0 < len(comment) <= COMMENT_MAX:
            raise ValueError(f"comment must be 1 to {COMMENT_MAX} characters")
        out["url"] = url or str(spec.get("url", ""))
        if not re.search(r"(?:shorts/|v=|youtu\.be/)[\w-]{6,}", out["url"]):
            raise ValueError("comment needs the video's URL (--url, as the upload step printed)")
        out["comment"] = comment
    return out


def render(cfg: dict) -> str:
    """The template with CFG written in, ready for browser_run_code."""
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
    args = ap.parse_args(argv)
    out = args.out or args.spec.with_name(f"{args.spec.stem}.{args.step}.js")
    try:
        cfg = config(args.spec, args.step, args.url)
        if out.resolve() in (args.spec.resolve(), pathlib.Path(cfg.get("file", "/")).resolve()):
            raise ValueError("--out must not overwrite the spec or the video")
        out.write_text(render(cfg), encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError) as err:
        print(f"{args.spec}: {err}", file=sys.stderr)
        return 2
    print(f"{out.resolve()}")
    print(f"run: browser_run_code with filename={out.resolve()}")
    if args.step == "upload":
        print("then cancel the MCP's own file chooser: browser_file_upload with no paths")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
