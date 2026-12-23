#!/usr/bin/env python3
"""Stop guard: a final message that says an email still has to be sent needs a fresh look at
the drafts folder.

The hooks.json Stop hook runs this when the check_sent_drafts option is on. It reads the final
message from the hook input (`last_assistant_message`; the transcript may not hold it yet) and
the session's mail calls from the end of the transcript. The stop is refused once when a
sentence tells the user that an email, reply or draft is waiting to be sent and no call since
the user's last message, at most FRESH_SEC old, looked at the drafts:

- a full listing (a Gmail connector's list_drafts without a query, or epistole's search for
  `in:drafts` alone) covers every sentence about that mailbox. Each connector lists one
  account, so every connected one is needed unless the sentence names the listed one.
  epistole with account "all" covers all its accounts. Gmail connectors' search_threads never
  returns drafts, so it does not count.
- a narrow look (a listing with a query, one opened draft, a draft made or updated) covers the
  sentences that share a name or subject word with it, or name nobody.

A Stop hook runs after the message is shown: the refusal makes Claude correct it in the same
turn, and hides nothing. With `stop_hook_active` set it never refuses. The wording match is a
heuristic that prefers a needless listing to a missed one. Input that cannot be read is
allowed and logged (sent-drafts.jsonl): the guard checks wording, not data safety.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import json
import os
import sys
import time

OPTION = "check_sent_drafts"
# A message without one of these cannot match MAIL below, so it is let go before any import.
MAIL_WORDS = ("mail", "draft", "repl", "follow-up", "follow up", "followup")
# The user can send a draft at any moment without a word to the session, so an old look proves
# nothing. In the transcripts this was measured on, every listing was under 12 minutes old
# when the message that relied on it was written.
FRESH_SEC = 15 * 60
BLOCK = 1 << 20
TAIL_MAX = 32 * BLOCK  # the most transcript read from the end
HEAD = BLOCK  # where Claude Code writes the connected tools and their accounts
UNIT_MAX = 600


def emit_block(reason: str) -> None:
    print(json.dumps({"decision": "block", "reason": reason}))


# --- the wording -------------------------------------------------------------------------


# The patterns, compiled without regard to case on the first message that holds a mail word.
MAIL = r"(?:e-?mail(?:s|ed)?|mails?|gmail|drafts?|drafted|repl(?:y|ies)|follow[- ]?ups?)"
WHOSE = r"(?:your|my|his|her|their|the|[\w.]+'s?)"
FOLDER = rf"\bin (?:{WHOSE} (?:\w+ ){{0,3}}(?:drafts|gmail)\b|(?-i:(?:\w+ )?(?:Drafts|Gmail))\b)"
VERB = r"(?:send|re-?send|hit send|press send|click send)"
# What may come before an imperative at the start of a sentence: "Today:", "you can just".
LEAD = (
    r"^(?:[^\w]*(?:[\w',&/ -]{1,60}[:.\u2014\u2013]\s*)?)?[^\w]*"
    r"(?:(?:please|just|then|so|now|and|or|next|first|also|finally|today|tomorrow|you|only"
    r"|still|can|could|should|may|might|must|need to|needs to|have to|want to|\w+day|\w+,)\s+){0,6}"
)
PATTERNS = {
    "mail": rf"\b{MAIL}\b",
    "folder": FOLDER,
    "draft": r"\bdraft(?:s|ed)?\b",
    # "Send Ann the reply", "read it, then send", "ready for you to send", "needs sending".
    "send": (
        rf"{LEAD}{VERB}\b|\b(?:and|then|just|please|to|or|so|can|you|should|must)\W{{1,4}}{VERB}\b"
        rf"|,\s+{VERB}\b|\bneeds? sending\b|\bsending (?:the|it|that|this|them|your)\b"
        r"|\b(?:yours?|left|you)\b[^.]{0,30}\bto send\b"
    ),
    "unsent": (
        r"\bunsent\b|\bnot (?:yet )?sent\b|\b(?:has|have)(?:n't| not) been sent\b"
        r"|\b(?:is|was|are|were)(?:n't| not) sent\b"
        r"|\bdrafts(?: folder)? (?:(?:still|now|already|also) )?(?:has|have|holds?)\b"
        rf"|\b{MAIL}\b[^.]{{0,60}}\b(?:is|are) (?:now |all )?ready\b(?! to (?!send|go)\w)"
        r"|\bstill (?:to|needs?|has to|have to) (?:be )?(?:sent|send|go)\b"
        r"|\b(?:to|must|should) (?:still )?be sent\b|\bwaiting (?:for|on) (?:you|your)\b"
        r"|\b(?:ready|waiting|there|yours?)\b[^.]{0,40}\bto (?:\w+ and )?(?:send|go)\b"
        r"|\bready (?:when|whenever) you\b"
    ),
    "present": (
        r"\b(?:is|are|'s|still|waiting|waits?|sits?|sitting|ready|left|put|saved|remains?"
        r"|drafted|has|have|wrote|moved)\b|^\W*(?:the |your |a )?(?:draft|reply|e-?mail)"
    ),
    # Nothing there, or no longer there.
    "gone": (
        r"(?:\bno longer\b|\bnothing\b|n't\b|\bnot\b|\bgone\b|\bno\b|\bnone\b)[^.;]{0,30}"
        + FOLDER
        + r"|"
        + FOLDER
        + r"[^.;]{0,30}(?:\banymore\b|\bis empty\b)|\bdrafts(?: folder)? (?:is|are) empty\b"
    ),
    # Someone else sends, or nobody is told to.
    "other": (
        rf"\b(?:do ?n't|do not|never|not to|wo ?n't|will not|cannot|can't|not|no need to"
        rf"|need(?:n't| not))\s+(?:\w+\s+){{0,2}}{VERB}\b"
        rf"|\b(?:i|we|i'll|he|she|they|who|it)(?:'ll| will| can| could| would|'d)?"
        rf"(?: \w+)? {VERB}\b|\b{VERB} (?:me|us|you|back)\b|\bdid (?:you|i|we)\b"
        rf"|\b(?:nothing|no one|nobody)\b[^.;:]{{0,40}} (?:{VERB}|sending)\b"
        rf"|\b(?:hopes?|plans?|plan is|asks?|asked|him|her|them) to {VERB}\b"
    ),
    "offer": (
        r"\b(?:want|like) me to\b|\b(?:should|shall|can|could) i\b|\bif you(?:'d| would) like\b"
        r"|\bsay (?:the word|yes|[\"'])"
        r"|\bi(?: can| could|'d) (?:draft|write|put|type|check)\b"
    ),
    # A draft that does not exist yet.
    "future": (
        r"\b(?:will|would)\b|'ll\b|\bwo ?n't\b|\b(?:goes?|lands?|gets?) in(?:to)?\b"
        r"|^\W*(?:when|after|if|once)\b(?! you)"
    ),
    # A sentence that names a coming event can still say what waits today.
    "still": r"\bstill\b|\bunsent\b|\bnot sent\b",
    # Messages that are not mail, unless the sentence also names an email or a mail folder.
    "elsewhere": (
        r"\b(?:discord|linkedin|whatsapp|slack|telegram|text message|dm|osf|github|issue|pr"
        r"|pull request|survey)\b"
    ),
    "email": r"\be-?mail(?:s|ed)?\b|\bgmail\b",
    "it": rf"\b(?:{VERB}|sending)(?: (?:it|them|this|that|both|one|either))?\b",
}


def _patterns() -> dict:
    import re

    return {name: re.compile(pattern, re.I) for name, pattern in PATTERNS.items()}


def units(text: str) -> list[str]:
    """TEXT's sentences, one line at a time, without code, quoted text or link targets."""
    import re

    text = text.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"(?ms)^[ \t]*(```|~~~).*?(?:^[ \t]*\1|\Z)", "", text)
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith(">"):
            continue
        line = re.sub(r"`[^`]*`", " ", line)
        line = re.sub(r"\]\([^)\s]*\)", "]", line)
        line = re.sub(r"https?://\S+", " ", line)
        line = re.sub(r"\b(Dr|Mr|Mrs|Ms|Prof|St|vs|No|a\.m|p\.m)\.(?=\s)", r"\1", line)
        line = line.replace("*", "").replace("__", "")
        for unit in re.split(r"(?<=[.!?])[\"')\]]*\s+", line):
            if unit.strip():
                out.append(unit.strip()[:UNIT_MAX])
    return out


def asks(text: str) -> list[str]:
    """The sentences of TEXT that say an email, reply or draft still has to be sent."""
    low = text.lower()
    if not any(w in low for w in MAIL_WORDS):
        return []
    p = _patterns()
    found = []
    mail_seen = False  # an earlier sentence was about mail, so "send it" can point at it
    for unit in units(text):
        about = p["mail"].search(unit)
        in_folder = p["folder"].search(unit)
        pointed = mail_seen and p["it"].search(unit)
        mail_seen = mail_seen or bool(about)
        if not about and not pointed:
            continue
        if p["elsewhere"].search(unit) and not (p["email"].search(unit) or in_folder):
            continue
        if p["offer"].search(unit) or p["gone"].search(unit):
            continue
        future = p["future"].search(unit) and not p["still"].search(unit)
        if p["unsent"].search(unit) and not future:
            found.append(unit)
        elif in_folder and p["draft"].search(unit) and p["present"].search(unit) and not future:
            found.append(unit)
        elif p["send"].search(unit) and not future and not p["other"].search(unit):
            found.append(unit)
    return found


# --- the transcript ----------------------------------------------------------------------

LISTING = "__list_drafts"
EPISTOLE_SEARCH = "epistole__search"
# Calls that show or make one draft; `send_draft` and `delete_draft` leave none behind.
ONE_DRAFT = ("__get_draft", "__create_draft", "__update_draft")
# User lines Claude Code writes itself. Older versions mark them by their text only.
NOT_TYPED = (
    "<task-notification",
    "<local-command",
    "<system-reminder",
    "[Request interrupted",
    "Stop hook feedback",
)


def typed_by_user(entry: dict) -> bool:
    """Whether a transcript line is a message from the user: typed, queued mid-turn, or a slash
    command. Tool results, notifications, other sessions' messages, scheduled prompts,
    compaction summaries and hook feedback are not."""
    if entry.get("isSidechain") or entry.get("isMeta") or entry.get("isCompactSummary"):
        return False
    source = entry
    if entry.get("type") == "attachment":
        source = entry.get("attachment")
        if not isinstance(source, dict) or source.get("type") != "queued_command":
            return False
        if source.get("commandMode") != "prompt" or source.get("isMeta"):
            return False
        content = source.get("prompt")
    elif entry.get("type") == "user":
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
    else:
        return False
    origin = source.get("origin")
    if isinstance(origin, dict) and origin.get("kind", "human") != "human":
        return False
    if isinstance(content, list):
        blocks = [b for b in content if isinstance(b, dict)]
        if any(b.get("type") == "tool_result" for b in blocks):
            return False
        # A reminder Claude Code puts before the typed text is a block of its own.
        texts = [str(b.get("text", "")) for b in blocks]
        content = next((t for t in texts if not t.lstrip().startswith(NOT_TYPED)), None)
    return isinstance(content, str) and not content.lstrip().startswith(NOT_TYPED)


def lines_from_end(fh, size: int):
    """The complete lines of the last TAIL_MAX bytes of FH, last first."""
    pos, rest = size, b""
    stop = max(0, size - TAIL_MAX)
    while pos > stop:
        step = min(BLOCK, pos - stop)
        pos -= step
        fh.seek(pos)
        lines = (fh.read(step) + rest).split(b"\n")
        rest = lines[0]  # may start before this block
        yield from reversed(lines[1:])
    if pos == 0:
        yield rest


class Call:
    """One mail call: the tool's name, its input, and its result's text."""

    def __init__(self, name: str, tool_input: dict, call_id: str) -> None:
        self.name, self.input, self.id = name, tool_input, call_id
        self.result = ""


def _tool_uses(entry: dict) -> list[dict]:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]


def _is_mail_call(name: str) -> bool:
    return name.endswith((LISTING, EPISTOLE_SEARCH, *ONE_DRAFT))


def recent_calls(path: str, since: str) -> tuple[list[Call], bytes]:
    """The mail calls since the user's last message, and no older than SINCE (a UTC time as
    the transcript writes it), whose result is not an error, plus the start of the transcript.
    Raises OSError or ValueError when the transcript cannot be read as one."""
    calls: list[Call] = []
    results: list[bytes] = []
    read_any = False
    with open(path, "rb") as fh:
        head = fh.read(HEAD)
        size = fh.seek(0, os.SEEK_END)
        for line in lines_from_end(fh, size):
            if b'"tool_result"' in line:
                results.append(line)
                continue
            if not (b'"assistant"' in line or b'"user"' in line or b'"queued_command"' in line):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # a line cut by a crash, or still being written
            if not isinstance(entry, dict):
                continue
            read_any = True
            if typed_by_user(entry):
                break
            if entry.get("type") != "assistant" or entry.get("isSidechain"):
                continue
            stamp = entry.get("timestamp")
            if isinstance(stamp, str) and stamp < since:
                break
            for use in _tool_uses(entry):
                name, tool_input = use.get("name"), use.get("input")
                if isinstance(name, str) and _is_mail_call(name):
                    call_input = tool_input if isinstance(tool_input, dict) else {}
                    calls.append(Call(name, call_input, str(use.get("id"))))
    if not read_any and not results:
        raise ValueError("the transcript holds no messages")
    return [c for c in calls if _finished(c, results)], head


def _finished(call: Call, results: list[bytes]) -> bool:
    """Whether CALL's result is not an error, keeping its text. No result yet counts as done."""
    for line in results:
        if call.id.encode() not in line:
            continue
        try:
            content = json.loads(line)["message"]["content"]
        except (ValueError, KeyError, TypeError):
            continue
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("tool_use_id") == call.id:
                call.result = json.dumps(block.get("content"), ensure_ascii=False)
                return not block.get("is_error")
    return True


# --- what the calls show -----------------------------------------------------------------

# Words that say nothing about which draft a sentence means.
COMMON = frozenset(
    "a about after again all also an and any are as asking asks at attached be been before but by"
    " can cc com correct draft drafted drafts edu email emails evening everything first for from"
    " fwd get gmail good has have he her here his hours how i if in inbox into is it its just last"
    " later left like mail me message morning my need needs new next no not note now of on once"
    " one only open or org other our out over please quick ready reply replies review right send"
    " sending sent short she should so still subject text than thanks that the their them then"
    " there these they thing things this those to today tomorrow tonight two unsent update up us"
    " version waiting was we week were what when whenever which while who will with yes you your"
    " yours re afternoon follow followup monday tuesday wednesday thursday friday saturday sunday"
    " january february march april may june july august september october november december".split()
)
NOT_MAILBOX = frozenset(
    "com edu org net gov co uk io gmail googlemail google mail email outlook www".split()
)


def _words(text: str) -> set[str]:
    """TEXT's words of three letters or more that could tell one draft from another. An
    address gives its local part: every colleague shares the domain."""
    import re

    text = re.sub(r"@[\w.-]+", " ", text.lower())
    return {w for w in re.findall(r"[^\W_]{3,}", text) if w not in COMMON}


def _names(text: str) -> set[str]:
    """The capitalised words of TEXT, lower-cased, less the common ones."""
    import re

    return _words(" ".join(re.findall(r"\b[^\W\d_a-z]\w+", text)))


def _flat(value: object) -> str:
    return " ".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _drafts_query(query: str) -> str | None:
    """The rest of an epistole QUERY that searches drafts, or None when it does not."""
    import re

    rest, n = re.subn(r"(?<![\w-])(?:in|is|label):drafts?\b", " ", query, flags=re.I)
    return rest.strip() if n else None


class Looks:
    """What the calls showed: whole mailboxes, and single drafts by their words."""

    def __init__(self, calls: list[Call], head: bytes) -> None:
        import re

        names = [c.name.encode() for c in calls]
        joined = head + b" ".join(b'"' + n + b'"' for n in names)
        self.connectors = {
            m.decode() for m in re.findall(rb'"(mcp__[\w-]+?__list_drafts)"', joined)
        }
        found = re.search(rb'"(mcp__[\w-]*epistole__search)"', joined)
        self.epistole = found.group(1).decode() if found else None
        self.accounts = self._accounts(head)
        self.everywhere = False
        self.listed: set[str] = set()  # connectors listed whole
        self.aliases: set[str] = set()  # epistole accounts listed whole
        self.narrow: set[str] = set()
        self.any_narrow = False
        for call in calls:
            self._add(call)

    @staticmethod
    def _accounts(head: bytes) -> dict[str, set[str]]:
        """Each connector's list_drafts tool and the words of its account's domain, from the
        server instructions Claude Code writes near the transcript's start."""
        import re

        found = {}
        pattern = rb"## claude\.ai ([\w. -]{1,80}?)\\nAccount address: [\w.+-]+@([\w.-]+)"
        for name, domain in re.findall(pattern, head):
            tool = "mcp__claude_ai_" + re.sub(r"[^\w-]", "_", name.decode()) + LISTING
            labels = domain.decode().lower().split(".")
            found[tool] = {w for w in labels if len(w) > 2 and w not in NOT_MAILBOX}
        return found

    def _add(self, call: Call) -> None:
        import re

        shown = _flat(call.input.get("query"))
        if call.name.endswith(EPISTOLE_SEARCH):
            rest = _drafts_query(shown)
            if rest is None:
                return
            alias = _flat(call.input.get("account")).lower()
            # An account that failed is listed under "errors", so the look was not whole.
            if not rest and alias == "all" and not re.search(r'errors\\+"', call.result):
                self.everywhere = True
            elif not rest and alias != "all":
                self.aliases.add(alias)
            else:
                self._one(rest, call.result)
        elif call.name.endswith(LISTING):
            if shown.strip():
                self._one(shown, call.result)
            else:
                self.listed.add(call.name)
        else:
            fields = " ".join(_flat(call.input.get(k)) for k in ("to", "cc", "subject"))
            # The greeting names the reader; the rest of a body may name anyone.
            greeting = _flat(call.input.get("body")).lstrip().partition("\n")[0][:120]
            self._one(fields, f"{greeting} {call.result}")

    def _one(self, words: str, text: str) -> None:
        self.any_narrow = True
        self.narrow |= _words(words) | _names(text)

    def cover(self, unit: str) -> bool:
        """Whether a look covers UNIT, a sentence that says an email is still to be sent."""
        import re

        if self.everywhere:
            return True
        if self.listed and self.listed >= self.connectors:
            return True
        words = _words(unit)
        if words & self.aliases:
            return True
        if any(words & self.accounts.get(tool, set()) for tool in self.listed):
            return True
        if not self.any_narrow:
            return False
        # "It is in your drafts, with Ann copied" says more about the draft just looked at.
        if re.match(r"\W*(?:it|this|they|these|both)\b", unit, re.I):
            return True
        # "your Work Gmail drafts" names a mailbox, not a draft, and a sentence's first word is
        # capitalised whatever it is.
        rest = re.sub(r"(?i)\b\w+ (?=(?:gmail|drafts|inbox|mailbox)\b)", "", unit)
        first = re.match(r"\W*\w+", rest)
        named = _names(rest[first.end() :] if first else rest)
        return not named or bool(_words(rest) & self.narrow)

    def calls_to_make(self) -> str:
        if self.epistole:
            return f'{self.epistole} with account "all" and query "in:drafts"'
        missing = sorted(self.connectors - self.listed)
        if missing:
            return " and ".join(missing)
        return "your mail tool that lists the drafts folder, for every mailbox"


def reason_for(unit: str, looks: Looks) -> str:
    said = unit if len(unit) <= 160 else unit[:157] + "..."
    return (
        f'phylax {OPTION}: your message says an email still has to be sent ("{said}"), but you '
        "have not looked at the drafts since the user's last message, and they may have sent it "
        f"already. Call {looks.calls_to_make()} now, then search Sent for that person. If it was "
        "sent, tell the user your message was wrong; if it is still a draft, say you checked. "
        "If you have no mail tool, say you could not check. If that sentence is not about an "
        "email, just end your turn."
    )


# --- the hook ----------------------------------------------------------------------------


def unchecked(why: str, data: object = None) -> None:
    """Report input the guard could not read: stderr, and a line in sent-drafts.jsonl."""
    print(f"phylax {OPTION}: {why}; allowed", file=sys.stderr)
    try:
        import jsonl_log
        from git_options import state_home

        session = data.get("session_id") if isinstance(data, dict) else None
        row = {"event": "unchecked", "guard": OPTION, "reason": why, "session_id": session}
        jsonl_log.append(state_home() + "/phylax/sent-drafts.jsonl", row)
    except Exception:
        pass


def verdict(message: str, transcript: str, now: float) -> tuple[str, str] | None:
    """The sentence that needs a look at the drafts and the refusal, or None. Raises when the
    transcript cannot be read."""
    found = asks(message)
    if not found:
        return None
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - FRESH_SEC))
    looks = Looks(*recent_calls(transcript, since))
    unit = next((u for u in found if not looks.cover(u)), None)
    return (unit, reason_for(unit, looks)) if unit else None


def main() -> int:
    data = None
    try:
        data = json.loads(sys.stdin.buffer.read())
        if data.get("stop_hook_active"):
            return 0  # one refusal a turn, whichever Stop hook made it
        message = data.get("last_assistant_message")
        if not message:
            return 0  # a turn that ended without text
        refused = verdict(message, str(data.get("transcript_path") or ""), time.time())
    except Exception as exc:
        unchecked(f"cannot check the message ({type(exc).__name__}: {exc})", data)
        return 0
    if refused:
        unit, reason = refused
        emit_block(reason)
        try:
            import denial_log

            denial_log.record_denial(data, OPTION, reason, command=unit, pending=False)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    # The script's folder, even under PYTHONSAFEPATH or -P, which leave it off sys.path.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
