"""schole-login and schole-sweep: sign in once in a real browser, then read the site headless."""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import sys
import time
from collections.abc import Callable, Generator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from schole import config, d2l, fetch, ledger, remind, skiplist, state, sync

LOGIN_WAIT = 600  # seconds the login window waits for the user to finish signing in
POLL = 3
ARGS = ["--password-store=basic"]  # one cookie store for the headed and headless runs
NEEDS_LOGIN = "needs login: run !schole-login in Claude Code, or schole-login in a terminal"
SESSION = "session-cookies.json"  # in the profile; Chromium drops session cookies on close
# (its restore-last-session preference would keep them but reopen the last tab on every run)
EXIT_CODES = """exit codes:
  0    done
  1    a missing or bad setting (schole.toml, --site, --timezone, --classes, a bad state file),
       a state file that could not be saved, or sign-in not finished
  2    an unknown option, a --since that is not a number, or schole-fetch without --list
       or --download
  3    needs login: run !schole-login
  4    the site or the browser failed; the line names the fix
  5    schole-remind found no course for the term
  127  uv is not on PATH"""
LOGIN_EPILOG = f"""examples:
  schole-login --site https://mycourses.example.edu --term 2261 --timezone America/New_York
  schole-login               sign in again with the saved settings
  schole-login --status      check the sign-in without a window

{EXIT_CODES}"""
SWEEP_EPILOG = f"""examples:
  schole-sweep                              the last 24 hours
  schole-sweep --since "$(date -d '7 days ago' +%s)"   (macOS: date -v-7d +%s)

output lines: OK, APIFAIL, ANNOUNCE, CONTENT, DUE, PASTDUE, SKIP (see /schole:courses).
SKIP is an assignment on schole.toml's skip list, or one whose title is tagged optional
("Bonus reading", "Lab 6 (optional)"): it is not due work.

{EXIT_CODES}"""
FETCH_EPILOG = f"""examples:
  schole-fetch --list --classes ~/classes           what is new, and what repos hold
  schole-fetch --list --classes ~/classes --record  the same, then mark it seen
  schole-fetch --download --classes ~/classes       new files and announcements into each repo

--list output lines: COURSE, MODULE, APIFAIL. It reads each course's content tree only:
nothing is opened or downloaded, so nothing is marked read.

--download writes new and updated content files and full announcements under each class repo's
mycourses/ folder, uncommitted. A file whose bytes the repo already holds is not written; one
schole wrote and you changed is never written over (the update lands beside it, dated).
The first run records the files already on the site as delivered and downloads only the
announcements; --all downloads those files too (try it with --dry-run first).
Downloading a file may count as viewing it on the site. Output lines: COURSE, FILE (NEW,
UPDATED, BESIDE, PRESENT, SAME, WOULD WRITE), BASELINE, APIFAIL, SKIP, REFUSED.

{EXIT_CODES}"""
LEDGER_EPILOG = f"""examples:
  schole-ledger                 every item in every current course, soonest first
  schole-ledger --open          only items not known to be done
  schole-ledger --record        the same, then save it as seen, so NEW marks start over

output lines: OK, APIFAIL, ITEM, SKIP (see /schole:courses). NEW marks an item that is new or
changed since the last --record; the first recorded run marks nothing. SKIP is an item on
schole.toml's skip list, or one whose title is tagged optional. Reads lists
only: nothing is opened, so nothing is marked read.

{EXIT_CODES}"""
REMIND_EPILOG = f"""examples:
  schole-remind --dry-run                      what it would write, writing nothing
  schole-remind --needs-you ~/briefing/needs-you.md --alerts ~/.local/state/fleet/alerts.jsonl

Reads the ledger and records it, then keeps one line per open item under the file's
"Needs you" heading: new items, then 7, 2, 1 and 0 days before they are due, and once if they
came due unsubmitted. Done items lose their line. On an item's due day it appends one wake line
to --alerts. A sign-in or site failure gets its own line until a run reads again. Without
--needs-you it only prints. SCHOLE_NEEDS_YOU and SCHOLE_ALERTS set the defaults. It never
submits anything.

output lines: LINE, DROP, PUSH, APIFAIL, then what was written

{EXIT_CODES}"""
CHROMIUM = "uv run --no-project --with playwright==1.63.0 playwright install chromium"


def browser_failure(exc: Exception) -> str:
    """A Playwright failure as one line naming the fix."""
    text = str(exc)
    if "Executable doesn't exist" in text:
        return f"Chromium is not installed for schole; run: {CHROMIUM}"
    if "ProcessSingleton" in text or "SingletonLock" in text:
        return "the browser profile is in use; close the schole-login window and try again"
    if "closed" in text.lower():
        return "the browser window closed before the site answered"
    return f"the browser failed: {text.splitlines()[0][:200] if text else type(exc).__name__}"


def is_browser_error(exc: Exception) -> bool:
    return type(exc).__module__.startswith("playwright")


@contextlib.contextmanager
def browser(base: Path, site: str, headless: bool) -> Generator[Any, None, None]:
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    profile = config.profile(base)
    saved = profile / SESSION
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile), headless=headless, channel="chromium", args=ARGS
        )
        try:
            restore_session(ctx, saved, site)
            yield ctx
            keep_session(ctx, saved, site)
        finally:
            ctx.close()


def site_session(cookies: Any, site: str) -> list[dict]:
    """The cookies that end with the browser and that the site itself receives."""
    host = urlsplit(site).hostname or ""
    out = []
    for c in cookies if isinstance(cookies, list) else []:
        if not isinstance(c, dict) or c.get("expires", -1) != -1:
            continue
        domain = str(c.get("domain", "")).lstrip(".")
        if domain and (host == domain or host.endswith("." + domain)):
            out.append(c)
    return out


def restore_session(ctx: Any, path: Path, site: str) -> None:
    """Add back the site's session cookies the last run kept; a missing or bad file adds none."""
    try:
        cookies = site_session(json.loads(path.read_text()), site)
    except (OSError, ValueError):
        return
    if not cookies:
        return
    try:
        ctx.add_cookies(cookies)
    except Exception as exc:
        if not is_browser_error(exc):
            raise
        print(
            f"schole: could not restore the saved sign-in: {browser_failure(exc)}", file=sys.stderr
        )


def keep_session(ctx: Any, path: Path, site: str) -> None:
    """Save the site's session cookies, readable by the user only, once the site accepts them.
    An ended session, a failing site or a closed browser leaves the saved file as it was."""
    try:
        if not signed_in(ctx, site):
            return
        cookies = site_session(ctx.cookies(), site)
    except d2l.SiteError:
        return
    except Exception as exc:
        if not is_browser_error(exc):
            raise
        return
    try:
        config.write_private(path, json.dumps(cookies))
    except OSError as exc:
        print(f"schole: could not save the sign-in to {path}: {exc}", file=sys.stderr)


def answered(path: str, call: Callable[[], tuple[int, Any]], empty: Any) -> tuple[int, Any]:
    """One GET; a browser error (a timeout, a reset, a closed browser) is status 0, said on
    stderr, so it fails that one list or file the way an HTTP error does, not the whole run."""
    try:
        return call()
    except Exception as exc:
        if not is_browser_error(exc):
            raise
        print(f"schole: {path}: {browser_failure(exc)}", file=sys.stderr)
        return 0, empty


def getter(ctx: Any, site: str, soft: bool = True) -> d2l.Get:
    """GETs on the allowlist. `soft=False` lets a browser error raise: a sign-in check must
    see a closed window at once, not poll it as a site that does not answer."""

    def get(path: str) -> tuple[int, str]:
        def call() -> tuple[int, str]:
            r = ctx.request.get(site + path, max_redirects=0, timeout=30_000)
            return r.status, r.text()

        return answered(path, call, "") if soft else call()

    return d2l.guarded(get)


def signed_in(ctx: Any, site: str) -> bool:
    try:
        d2l.courses(getter(ctx, site, soft=False), "")
    except d2l.NoSession:
        return False
    return True


def update_config(base: Path, args: argparse.Namespace) -> None:
    """Save any of --site, --term and --timezone, keeping the saved values for the rest. The
    saved values come from the file as written, so a bad entry elsewhere in it (a malformed
    skip entry) cannot make them look unset; a file that is not TOML stops here unchanged."""
    if not (args.site or args.term is not None or args.timezone):
        return
    old = config.raw(base) or {}

    def kept(key: str) -> str | None:
        value = old.get(key)
        if value is not None and not isinstance(value, str):
            raise config.ConfigError(f"{key} in schole.toml must be a string; fix it by hand.")
        return value

    if args.site:
        site = config.check_site(args.site)
    elif kept("site"):
        site = config.check_site(kept("site") or "")
    else:
        raise config.ConfigError("give --site the first time, with --term.")
    cfg = config.Config(
        site,
        args.term if args.term is not None else (kept("term") or ""),
        config.check_zone(args.timezone) if args.timezone else kept("timezone"),
    )
    config.save(base, cfg)


def login(args: argparse.Namespace) -> int:
    base = config.home()
    update_config(base, args)
    cfg = config.load(base, lists=False)
    if args.status:
        with browser(base, cfg.site, headless=True) as ctx:
            ok = signed_in(ctx, cfg.site)
        state = "signed in" if ok else NEEDS_LOGIN + last_confirmed(base, cfg)
        print(f"{cfg.site}  term {cfg.term or '(all)'}  {state}")
        return 0 if ok else 3
    print(f"Sign in to {cfg.site} in the browser window that opens. schole never types into it.")
    print(f"This command waits up to {LOGIN_WAIT // 60} minutes, then closes the window.")
    with browser(base, cfg.site, headless=False) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(cfg.site + "/d2l/home")
        deadline = time.monotonic() + LOGIN_WAIT
        while time.monotonic() < deadline:
            try:
                if signed_in(ctx, cfg.site):
                    print(f"signed in to {cfg.site}")
                    return 0
                if not ctx.pages:
                    print("the browser window closed before sign-in finished.", file=sys.stderr)
                    return 1
            except d2l.SiteError:
                pass
            time.sleep(POLL)
    print("not signed in before the wait ran out; run schole-login again.", file=sys.stderr)
    return 1


def last_confirmed(base: Path, cfg: config.Config) -> str:
    """When the site last accepted the saved session, as a suffix for the needs-login line."""
    try:
        when = (config.profile(base) / SESSION).stat().st_mtime
    except OSError:
        return ""
    stamp = datetime.fromtimestamp(when, config.zone(cfg)).strftime("%a %b %d %H:%M %Z")
    return f" (the site last accepted the session {stamp})"


def sweep(args: argparse.Namespace) -> int:
    base = config.home()
    cfg = config.load(base)
    tz = config.zone(cfg)
    now = datetime.now(tz)
    since = datetime.fromtimestamp(args.since, tz) if args.since else now - timedelta(days=1)
    with browser(base, cfg.site, headless=True) as ctx:
        try:
            skipped = functools.partial(skiplist.reason, cfg.skip)
            lines = d2l.sweep(getter(ctx, cfg.site), cfg.term, since, now, tz, skipped)
        except d2l.NoSession:
            print(NEEDS_LOGIN + last_confirmed(base, cfg), file=sys.stderr)
            return 3
        except d2l.SiteError as exc:
            print(f"schole: the course site failed ({exc}); try again later.", file=sys.stderr)
            return 4
    courses = sum(1 for line in lines if line.startswith(("OK ", "APIFAIL ")))
    skips = sum(1 for line in lines if line.startswith("SKIP "))
    print(
        f"{cfg.site} since {since.strftime('%a %b %d %Y %H:%M %Z')}: {courses} courses"
        + (f", {skips} skipped" if skips else "")
    )
    print("\n".join(lines))
    return 0


def user_path(text: str) -> Path:
    """A path argument as typed: `uv run --directory` moves the process, so bin/schole-fetch
    passes the caller's folder in SCHOLE_CWD."""
    if not text.strip():
        raise config.ConfigError("an empty path was given; name a folder or file.")
    try:
        path = Path(text).expanduser()
    except RuntimeError:
        raise config.ConfigError(f"cannot expand {text!r}: no such user.") from None
    return path if path.is_absolute() else Path(os.environ.get("SCHOLE_CWD") or ".") / path


def bytes_getter(ctx: Any, site: str) -> sync.GetBytes:
    def get(path: str) -> tuple[int, bytes]:
        def call() -> tuple[int, bytes]:
            r = ctx.request.get(site + path, max_redirects=0, timeout=120_000)
            return r.status, r.body()

        return answered(path, call, b"")

    return sync.guarded_bytes(get)


def fetch_download(args: argparse.Namespace) -> int:
    base = config.home()
    cfg = config.load(base, lists=False)
    tz = config.zone(cfg)
    if args.classes is None:
        raise config.ConfigError("--download needs --classes, the folder of class repos.")
    classes = user_path(args.classes)
    if not classes.is_dir():
        raise config.ConfigError(f"--classes {args.classes!r} is not a folder.")
    path = sync.state_path() if args.state is None else user_path(args.state)
    sent = sync.load_state(path)
    lines: list[str] = []
    state = {k: dict(v) for k, v in sent.items()}
    code, saved = 0, True
    try:
        with browser(base, cfg.site, headless=True) as ctx:
            sync.run(
                getter(ctx, cfg.site), bytes_getter(ctx, cfg.site), cfg.term, classes, sent,
                datetime.now(tz), tz, args.dry_run, args.all, lines, state,
            )  # fmt: skip
    except d2l.NoSession:
        print(NEEDS_LOGIN + last_confirmed(base, cfg), file=sys.stderr)
        code = 3
    finally:  # whatever stopped the run, record what landed first, then say it
        if not args.dry_run and state != sent:
            try:
                sync.save_state(path, state)
            except OSError as exc:
                print(f"schole: could not save {path}: {exc}", file=sys.stderr)
                saved = False
        print(f"{cfg.site}: {sum(1 for x in lines if x.startswith('COURSE '))} courses")
        print("\n".join(lines))
    return code if saved else 1


def fetch_list(args: argparse.Namespace) -> int:
    base = config.home()
    cfg = config.load(base, lists=False)
    path = fetch.state_path() if args.state is None else user_path(args.state)
    seen = fetch.load_state(path)
    classes = None if args.classes is None else user_path(args.classes)
    if classes is not None and not classes.is_dir():
        raise config.ConfigError(f"--classes {args.classes!r} is not a folder.")
    with browser(base, cfg.site, headless=True) as ctx:
        try:
            lines, state = fetch.list_lines(getter(ctx, cfg.site), cfg.term, seen, classes)
        except d2l.NoSession:
            print(NEEDS_LOGIN + last_confirmed(base, cfg), file=sys.stderr)
            return 3
    print(f"{cfg.site}: {sum(1 for x in lines if x.startswith(('COURSE ', 'APIFAIL ')))} courses")
    print("\n".join(lines))
    if args.record:
        try:
            fetch.save_state(path, state)
        except OSError as exc:
            print(f"schole: could not save {path}: {exc}", file=sys.stderr)
            return 1
        print(f"recorded {path}")
    return 0


def ledger_cmd(args: argparse.Namespace) -> int:
    base = config.home()
    cfg = config.load(base)
    tz = config.zone(cfg)
    now = datetime.now(tz)
    path = ledger.state_path() if args.state is None else user_path(args.state)
    seen = ledger.load_state(path)
    with browser(base, cfg.site, headless=True) as ctx:
        try:
            lines, state, ledgers = ledger.run_lines(
                getter(ctx, cfg.site), cfg.term, now, tz, seen, args.open, cfg.skip
            )
        except d2l.NoSession:
            print(NEEDS_LOGIN + last_confirmed(base, cfg), file=sys.stderr)
            return 3
    items = sum(len(x.items) for x in ledgers)
    new = sum(1 for line in lines if line.startswith("ITEM ") and ":: NEW" in line)
    first = " (first recorded run: nothing is marked NEW)" if seen is None else ""
    print(f"{cfg.site}: {len(ledgers)} courses, {items} items, {new} NEW{first}")
    print("\n".join(lines))
    if args.record:
        try:
            ledger.save_state(path, state)
        except OSError as exc:
            print(f"schole: could not save {path}: {exc}", file=sys.stderr)
            return 1
        print(f"recorded {path}")
    return 0


def push(alerts: Path, site: str, item: Any, line: str, why: str = "needs login") -> bool:
    """Append one wake line; False, said on stderr, when the alerts file cannot be written."""
    try:
        remind.alert(alerts, site, item, line, why)
    except OSError as exc:
        print(f"schole: could not write {alerts}: {exc}", file=sys.stderr)
        return False
    return True


def bad_config(
    todo: Path | None, alerts: Path | None, sent_path: Path, exc: config.ConfigError
) -> None:
    """A schole.toml that does not load (a malformed skip entry, say) stops the daily run, so it
    gets the to-do line and the once-a-day push a lapsed sign-in gets, until a run reads again.
    With no to-do file the run only prints and records nothing, as every other failure does."""
    if todo is None:
        return
    why = f"has a bad setting ({d2l.clean(exc, 200)})"
    line = remind.login_line(why, "fix it, then run `schole-remind --dry-run` to check")
    done = remind.rewrite(todo, lambda t: remind.set_line(t, remind.LOGIN_KEY, line))
    if done not in ("written", "unchanged"):
        print(f"schole: the to-do file was not changed: {done}", file=sys.stderr)
        return
    try:
        sent, seen = remind.load_state(sent_path)
    except state.StateError:
        return
    entry = {**sent.get(remind.LOGIN_KEY, {}), "stage": "failing"}
    today = datetime.now().astimezone().date().isoformat()
    if alerts is not None and entry.get("pushed") != today:
        try:
            site = str((config.raw(config.home()) or {}).get("site") or "")
        except config.ConfigError:
            site = ""
        if push(alerts, site, None, line, "bad setting"):
            entry["pushed"] = today
    sent[remind.LOGIN_KEY] = entry
    with contextlib.suppress(OSError):
        remind.save_state(sent_path, sent, seen)


def remind_cmd(args: argparse.Namespace) -> int:
    base = config.home()
    todo_path = args.needs_you or os.environ.get("SCHOLE_NEEDS_YOU") or None
    alerts_path = args.alerts or os.environ.get("SCHOLE_ALERTS") or None
    todo = user_path(todo_path) if todo_path else None
    alerts = user_path(alerts_path) if alerts_path else None
    sent_path = remind.state_path()
    try:
        cfg = config.load(base)
    except config.ConfigError as exc:
        if not args.dry_run:
            bad_config(todo, alerts, sent_path, exc)
        raise
    tz = config.zone(cfg)
    now = datetime.now(tz)
    today = now.date()
    sent, seen = remind.load_state(sent_path)
    if todo is None and not args.dry_run:
        print("schole: no --needs-you (or SCHOLE_NEEDS_YOU): printing only, nothing recorded.")
        args.dry_run = True
    failure, code, fix = None, 0, "run `schole-remind` by hand to see why"
    try:
        with browser(base, cfg.site, headless=True) as ctx:
            _, led_state, ledgers = ledger.run_lines(
                getter(ctx, cfg.site), cfg.term, now, tz, seen, skip=cfg.skip
            )
    except d2l.NoSession:
        failure, code, fix = "needs login", 3, "run `!schole-login`"
        print(NEEDS_LOGIN + last_confirmed(base, cfg), file=sys.stderr)
    except d2l.SiteError as exc:
        failure, code = f"could not be read ({d2l.clean(exc, 120)})", 4
        print(f"schole: the course site failed ({exc}).", file=sys.stderr)
    except Exception as exc:  # the browser, the network or the allowlist: still a missed read
        if not (is_browser_error(exc) or isinstance(exc, PermissionError)):
            raise
        why = browser_failure(exc) if is_browser_error(exc) else str(exc)
        failure, code = f"could not be read ({d2l.clean(why, 120)})", 4
        print(f"schole: {why}", file=sys.stderr)
    if failure is None and ledgers and all(len(x.failed) == len(ledger.KINDS) for x in ledgers):
        failure, code = "could not be read (every list failed)", 4  # a closed browser, say
    if failure is None and not ledgers:
        failure, code = "found no course for the term", 5
        fix = f"check the term code ({cfg.term!r}) with `!schole-login --term <code>`"
    if failure is not None:
        line = remind.login_line(failure, fix)
        print(f"LINE {line}")
        first = sent.get(remind.LOGIN_KEY, {}).get("pushed") != today.isoformat()
        if alerts is not None and first:
            print(f"PUSH {line}")
        if args.dry_run:
            return code
        done = "no to-do file"
        if todo is not None:
            done = remind.rewrite(todo, lambda t: remind.set_line(t, remind.LOGIN_KEY, line))
            if done not in ("written", "unchanged"):
                print(f"schole: the to-do file was not changed: {done}", file=sys.stderr)
                return code  # nothing recorded, so the next run writes and pushes again
        sent[remind.LOGIN_KEY] = {**sent.get(remind.LOGIN_KEY, {}), "stage": "failing"}
        if alerts is not None and first and push(alerts, cfg.site, None, line, failure):
            sent[remind.LOGIN_KEY]["pushed"] = today.isoformat()
        try:  # recorded before anything more is printed: a closed pipe cannot undo it
            remind.save_state(sent_path, sent, seen)
        except OSError as exc:
            print(f"schole: could not save the state: {exc}", file=sys.stderr)
        print(f"{todo}: {done}")
        return code
    p = remind.plan(ledgers, seen, sent, now, tz)
    if remind.LOGIN_KEY in p.state:
        p.lines[remind.LOGIN_KEY] = None
        p.state.pop(remind.LOGIN_KEY)
    for key, line in p.lines.items():
        print(f"LINE {line}" if line is not None else f"DROP {key}")
    for _, line in p.pushes:
        print(f"PUSH {line}")
    fails = [x for x in ledgers if x.failed]
    for x in fails:
        print(f"APIFAIL {d2l.clean(x.course.name)} :: " + " ".join(x.failed.values()))
    if args.dry_run:
        return 0
    if todo is not None:

        def change(text: str) -> str | None:
            for key, line in p.lines.items():
                new = remind.set_line(text, key, line)
                if new is None:
                    return None
                text = new
            return text

        done = remind.rewrite(todo, change)
        if done not in ("written", "unchanged"):
            print(f"schole: nothing recorded, so the next run tries again: {done}", file=sys.stderr)
            return 1
    if alerts is not None:
        for item, line in p.pushes:
            if push(alerts, cfg.site, item, line):
                p.pushed(item.key, today.isoformat())
    try:  # recorded before anything more is printed: a closed pipe cannot undo it
        remind.save_state(sent_path, p.state, led_state)
    except OSError as exc:
        print(f"schole: could not save the state: {exc}", file=sys.stderr)
        return 1
    if todo is not None:
        print(f"{todo}: {done}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="schole")
    sub = parser.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser(
        "login",
        prog="schole-login",
        help="sign in once in a browser window",
        description="Sign in to the course site once in a browser window; the sweep reuses it.",
        epilog=LOGIN_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    lg.add_argument("--site", help="the course site's https origin")
    lg.add_argument("--term", help="text every current course code contains, e.g. 2261")
    lg.add_argument("--timezone", help="IANA zone for printed times")
    lg.add_argument("--status", action="store_true", help="check the sign-in without a window")
    sw = sub.add_parser(
        "sweep",
        prog="schole-sweep",
        help="what changed since a time, and what is due",
        description="What changed on the course site since a time, and what is due.",
        epilog=SWEEP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sw.add_argument("--since", type=int, help="epoch seconds; default 24 hours ago")
    ft = sub.add_parser(
        "fetch",
        prog="schole-fetch",
        help="which course modules hold new or changed files",
        description="List the modules with new or changed files, from the content tree alone.",
        epilog=FETCH_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = ft.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="list; downloads nothing")
    mode.add_argument(
        "--download",
        action="store_true",
        help="download new and updated files and announcements into each class repo's mycourses/",
    )
    ft.add_argument("--classes", help="folder of class repos (required with --download)")
    ft.add_argument("--state", help="state file; default under ~/.local/state/schole")
    ft.add_argument("--record", action="store_true", help="save what the list showed as seen")
    ft.add_argument("--dry-run", action="store_true", help="with --download: write nothing")
    ft.add_argument(
        "--all",
        action="store_true",
        help="with --download: on the first run, download the files already on the site too",
    )
    ld = sub.add_parser(
        "ledger",
        prog="schole-ledger",
        help="every assignment, quiz, discussion and event with its due date and state",
        description="Every dropbox, quiz, discussion topic and calendar event in every current "
        "course, with its due date (or 'due date missing') and your own state.",
        epilog=LEDGER_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ld.add_argument("--open", action="store_true", help="only items not known to be done")
    ld.add_argument("--record", action="store_true", help="save what was listed as seen")
    ld.add_argument("--state", help="state file; default under ~/.local/state/schole")
    rm = sub.add_parser(
        "remind",
        prog="schole-remind",
        help="the daily reminder run: due-soon lines in a to-do file and a due-day push",
        description="Keep one line per open course item in a to-do file as it nears its due date.",
        epilog=REMIND_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rm.add_argument("--needs-you", help="the to-do file with a 'Needs you' heading")
    rm.add_argument("--alerts", help="JSON-lines file to append a wake line to on a due day")
    rm.add_argument("--dry-run", action="store_true", help="print only; write and record nothing")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "remind":
            return remind_cmd(args)
        if args.cmd == "ledger":
            return ledger_cmd(args)
        if args.cmd == "fetch":
            return fetch_download(args) if args.download else fetch_list(args)
        return login(args) if args.cmd == "login" else sweep(args)
    except state.StateError as exc:
        print(f"schole: {exc}", file=sys.stderr)
        return 1
    except config.ConfigError as exc:
        print(f"schole: {exc}", file=sys.stderr)
        return 1
    except d2l.SiteError as exc:
        print(f"schole: the course site failed ({exc}); try again later.", file=sys.stderr)
        return 4
    except Exception as exc:
        if not is_browser_error(exc):
            raise
        print(f"schole: {browser_failure(exc)}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
