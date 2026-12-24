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
  account, so every connected one is needed unless the sentence names the listed one, or
  someone whose draft it showed. epistole with account "all" covers all its accounts. Gmail
  connectors' search_threads never returns drafts, so it does not count.
- a narrow look (a listing with a query, one page of several, one opened draft, a draft made or
  updated) covers the sentences whose addressee it showed, or that name no addressee, unless
  they name another known mailbox. A search that found nothing showed no draft.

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
GREETING_MAX = 120


def emit_block(reason: str) -> None:
    print(json.dumps({"decision": "block", "reason": reason}))


# --- the wording -------------------------------------------------------------------------


# The patterns, compiled without regard to case on the first message that holds a mail word.
MAIL = r"(?:e-?mail(?:s|ed)?|mails?|gmail|drafts?|drafted|repl(?:y|ies)|follow[- ]?ups?)"
WHOSE = r"(?:your|my|his|her|their|the|[\w.]+'s?)"
FOLDER = (
    rf"\b(?:in|to) (?:{WHOSE} (?:\w+ ){{0,3}}(?:drafts|gmail)\b"
    r"|(?-i:(?:\w+ )?(?:Drafts|Gmail))\b|drafts\b(?! of))"
)
SEND = r"(?:re-?)?send"
VERB = r"(?:send|re-?send|hit send|press send|click send)"
# What may come before an imperative at the start of a sentence: "Today:", "you can just".
LEAD = (
    r"^(?:[^\w]*(?:[\w',&/ -]{1,60}[:.\u2014\u2013]\s*)?)?[^\w]*"
    r"(?:(?:please|just|then|so|now|and|or|next|first|also|finally|tomorrow|you|only"
    r"|still|can|could|should|may|might|must|need to|needs to|have to|want to|\w+day|\w+,)\s+){0,6}"
)
YOURS = (
    rf"\byou(?:'ll)?(?: (?:will|can|could|should|must|may|might|just|still|also|now|probably"
    rf"|(?:need|have|want) to))* {VERB}\b"
)
MEDIUM = (
    r"(?:discord|linkedin|whatsapp|slack|telegram|text message|dm|osf|github|issue|pr"
    r"|pull request|survey)"
)
PATTERNS = {
    "mail": rf"\b{MAIL}\b",
    "folder": FOLDER,
    "draft": r"\bdraft(?:s|ed)?\b",
    # "Send Ann the reply", "read it, then send", "ready for you to send", "needs sending".
    "send": (
        rf"{LEAD}{VERB}\b|{YOURS}"
        rf"|\b(?:and|then|just|please|free to|to|or|so|otherwise)\W{{1,4}}{VERB}\b"
        rf"|(?:[,;:|]\s|\(|\d\)\s|\s[-\u2014\u2013]\s){VERB}\b"
        r"|\bneeds? sending\b|\bsending (?:the|it|that|this|them|your)\b"
    ),
    "unsent": (
        r"\bunsent\b|\bnot (?:yet )?sent\b|\b(?:has|have)(?:n't| not)(?: yet)? been sent\b"
        r"|\b(?:have|is|was|are|were)n't sent\b"
        rf"|(?:n't| not)(?: yet)? gone out\b|\bforget to {SEND}\b"
        r"|\b(?:e-?mail|reply|follow-?up)\b[^.]{0,60}"
        r"\b(?:saved|left|sits?|waits?|still|only|just|remains?) (?:as |in )?(?:a )?draft\b"
        r"|\byou (?:did(?:n't| not) send|never sent)\b|\bnever (?:went out|got sent|been sent)\b"
        r"|\bdrafts(?: folder)? (?:(?:still|now|already|also) )?(?:has|have|holds?)\b"
        rf"|\b{MAIL}\b[^.]{{0,60}}\b(?:is|are) (?:now |all |\w+ and )?ready\b(?! to \w)"
        r"|\bstill (?:(?:needs?|has|have) )?to go\b"
        rf"|\b{MAIL} (?:is|are) (?:all )?good to go\b"
        r"|\b(?:to|must|should) (?:still )?be sent\b|\bwaiting (?:for|on) (?:you|your)\b"
        r"|\b(?:ready|waiting|there|yours?)\b[^.]{0,40}\bto (?:\w+ and )?go\b"
        r"|\bready (?:when|whenever) you\b"
    ),
    "present": (
        r"\b(?:is|are|'s|still|waiting|waits?|sits?|sitting|ready|left|put|saved|remains?"
        r"|drafted|has|have|wrote|moved|forget|find)\b"
        r"|^\W*(?:the |your |a )?(?:draft|reply|e-?mail)"
    ),
    # Nothing there, or no longer there.
    "gone": (
        r"\bno unsent\b|\bno (?:e-?mails?|drafts|replies) (?:needs?|are|left|waiting)\b"
        r"|(?:n't|\b(?:not|no longer|nothing|none|gone))"
        r" (?:is )?(?:(?:there|left|anywhere|waiting) )?(?:in|from)"
        r" (?:[\w']+ ){0,2}(?:drafts|gmail)\b"
        r"|(?:n't|\bnot) (?:see|find) (?:\w+ ){0,4}in (?:[\w']+ ){0,2}(?:drafts|gmail)\b"
        r"|\bno (?:\w+ )?(?:reply|draft|e-?mail) (?:\w+ ){0,3}in (?:[\w']+ ){0,2}(?:drafts|gmail)\b"
        r"|\b(?:drafts|gmail)\b[^.;]{0,30}\b(?:anymore|empty)\b"
    ),
    # Someone else sends, or nobody is told to.
    "other": (
        rf"(?:n't|\b(?:not|never|cannot|no need to))\s+(?:\w+\s+){{0,2}}{SEND}\b"
        rf"|\b(?:(?:i|we|he|she|they|who)(?:'d)?|it can|it could)"
        rf"(?: \w+){{0,2}} {SEND}\b"
        rf"|\b{SEND} (?:(?:(?:it|them) )?to me|me|us|you|back)\b|\bdid you (?:\w+ )?{SEND}\b"
        rf"|\b(?:nothing|no one|nobody)\b[^.;:]{{0,40}} {SEND}(?:ing)?\b"
        rf"|\b(?:hopes?|plans?|plan is|asks?|asked|him|her|them) to (?:\w+ )?{SEND}\b"
    ),
    "offer": (
        r"\b(?:want|like) me to\b|\b(?:should|shall|can|could) i\b"
        r"|\bsay (?:the word|yes|[\"'])"
        r"|\bi(?: can| could|'d) (?:draft|write|put|save|type|check)\b"
    ),
    # A draft that does not exist yet; "you'll just need to open it and send it" and "I'll leave
    # it in your drafts" are about one that does.
    "future": (
        r"(?<!-)\b(?!you(?:'ll| will) (?:find|see)\b)(?!\w+(?:'ll| will) (?:leave|stay|wait)\b)"
        r"(?!(?:you|it|e-?mail|reply|draft|follow-?up)(?:'ll| will)(?: \w+){0,2}"
        r" (?:need|have|want) to\b)\w[\w-]*(?:'ll| will| would)\b"
        r"|\bwo ?n't\b|\b(?:goes?|lands?|gets?) in(?:to)?\b"
    ),
    # "You can send it", "until you send it", but not "I'll write it so you can send it".
    "yours": rf"(?!(?<=so )you (?:can|could|just)\b){YOURS}",
    # Where another clause starts, whose "will" or "not" is not this one's.
    "break": r"[;:|(\u2014\u2013]|\s-\s|, (?=(?:so|but|and (?:the|your|it|both|two))\b)"
    rf"|, (?=(?:(?:please|just) )?{VERB}\b)",
    "condition": r"^\W*(?:when|after|if|once)\b(?! you)",
    # A sentence that names a coming event can still say what waits today.
    "still": r"\bstill\b|\bunsent\b|\bnot sent\b",
    # Messages that are not mail, unless the sentence also names an email or a mail folder, or
    # only says what the message is about.
    "elsewhere": rf"\b{MEDIUM}\b",
    "topic": rf"\babout (?:(?!(?:on|in|via)\b)\w+ ){{0,3}}{MEDIUM}\b",
    "email": r"\be-?mail|\bgmail\b",
    "it": rf"\b{SEND}(?:ing)?\b|\bit(?:'s| is) (?:still )?(?:unsent|not sent)\b",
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
        line = re.sub(r"\]\([^)\s]{0,500}\)", "]", line)
        line = re.sub(r"https?://\S+", " ", line)
        line = re.sub(r"\b(Dr|Mr|Mrs|Ms|Prof|St|vs|No|a\.m|p\.m)\.(?=\s)", r"\1", line)
        line = line.replace("*", "").replace("__", "")
        for unit in re.split(r"(?<=[.!?])[\"')\]]*\s+", line):
            if unit.strip():
                out.append(unit.strip()[:UNIT_MAX])
    return out


def _claims(p: dict, unit: str, in_folder) -> list:
    """The matches that say UNIT's email still has to be sent."""
    found = list(p["unsent"].finditer(unit))
    if in_folder and p["draft"].search(unit) and p["present"].search(unit):
        found.append(in_folder)
    # "I can't send it, so please send it yourself": the second one is the user's.
    others = [other.span() for other in p["other"].finditer(unit)]
    for told in p["send"].finditer(unit):
        if not any(start < told.end() <= end for start, end in others):
            found.append(told)
    return found


def _stands(p: dict, unit: str, claim) -> bool:
    """Whether CLAIM is about now. Only its own clause can excuse it: "I won't send email, so the
    reply waits for you" is a claim, and so is "It's still a draft, want me to send it?"."""
    breaks = list(p["break"].finditer(unit))
    start = max([b.end() for b in breaks if b.end() <= claim.end()], default=0)
    end = min([b.start() for b in breaks if b.start() >= claim.end()], default=len(unit))
    if p["gone"].search(unit, start, end) or p["offer"].search(unit, start, claim.end()):
        return False
    if p["still"].search(unit, start, end):
        return True
    # "Once he answers, a reply is ready to send": not yet. "Once you agree, send it": now.
    told = p["send"].fullmatch(claim.group()) and not claim.group().lower().startswith("to ")
    if p["condition"].search(unit) and not told:
        return False
    if any(yours.end() == claim.end() for yours in p["yours"].finditer(unit)):
        return True
    return not p["future"].search(unit, start, claim.end())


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
        elsewhere = any(p["elsewhere"].search(part) for part in p["topic"].split(unit))
        if elsewhere and not (p["email"].search(unit) or in_folder):
            continue
        if any(_stands(p, unit, claim) for claim in _claims(p, unit, in_folder)):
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
    command. Notifications, other sessions' messages, scheduled prompts, compaction summaries
    and hook feedback are not; nor are tool results, whose lines recent_calls takes first."""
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
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return False
    if isinstance(content, list):
        # A reminder Claude Code puts before the typed text is a block of its own.
        texts = [str(b.get("text")) for b in content if isinstance(b, dict)]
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
    """One mail call: the tool's name, its input, and what its result holds."""

    def __init__(self, name: str, tool_input: dict, call_id: str) -> None:
        self.name, self.input, self.id = name, tool_input, call_id
        self.shown: list[tuple[str, str]] = []  # the result's texts, each with its JSON key
        self.failed = False


def _flatten(value: object, key: str = "") -> list[tuple[str, str]]:
    """Every key and text of VALUE, with JSON that a text holds (an MCP result's, epistole's
    inside its wrapper) read as part of it."""
    if isinstance(value, dict):
        return [p for k, v in value.items() if v for p in [(str(k), ""), *_flatten(v, str(k))]]
    if isinstance(value, list):
        return [p for v in value for p in _flatten(v)]
    text = str(value)
    if key in ("", "text", "result"):
        try:
            return _flatten(json.loads(text[text.index("{") : text.rindex("}") + 1]))
        except ValueError:
            pass
    return [(key, text)]


def _blocks(entry: dict) -> list[dict]:
    """The content blocks of a transcript line's message."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _is_mail_call(name: str) -> bool:
    return name.endswith((LISTING, EPISTOLE_SEARCH, *ONE_DRAFT))


def recent_calls(path: str, since: str) -> tuple[list[Call], bytes]:
    """The mail calls since the user's last message, and no older than SINCE (a UTC time as
    the transcript writes it), newest first, plus the start of the transcript.
    Raises OSError or ValueError when the transcript cannot be read as one."""
    calls: list[Call] = []
    results: list[bytes] = []
    read_any = False
    with open(path, "rb") as fh:
        head = fh.read(HEAD)
        for line in lines_from_end(fh, os.path.getsize(path)):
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
            for use in _blocks(entry):
                name, tool_input = use.get("name"), use.get("input")
                if isinstance(name, str) and _is_mail_call(name):
                    call_input = tool_input if isinstance(tool_input, dict) else {}
                    calls.append(Call(name, call_input, str(use.get("id"))))
    if not read_any and not results:
        raise ValueError("the transcript holds no messages")
    _read_results(calls, results)
    return calls, head


def _read_results(calls: list[Call], results: list[bytes]) -> None:
    """Keep each call's result, and whether it failed. A call without a result yet did not."""
    import re

    by_id = {call.id: call for call in calls}
    for line in results:
        ids = re.findall(rb'"tool_use_id":\s*"([^"]+)"', line)
        try:
            if not any(i.decode() in by_id for i in ids):
                continue
            blocks = _blocks(json.loads(line))
        except (ValueError, AttributeError):
            continue
        for block in blocks:
            call = by_id.get(str(block.get("tool_use_id")))
            if call:
                call.shown = _flatten(block.get("content"))
                call.failed = bool(block.get("is_error"))


# --- what the calls show -----------------------------------------------------------------

# Words that say nothing about which draft a sentence means.
COMMON = frozenset(
    (
        "a about action after again all also an and any are as asking asks at attached be been"
        " before blocked bottom but by can cc com correct draft drafted drafts edu email emails"
        " evening everything first for from fwd get gmail good has have he her here his hours"
        " how i if in inbox into is it its just last later left like mail me message morning my"
        " need needs new next no not note now of on once one only open or org other our out over"
        " please quick ready reply replies review right send sending sent short she should so"
        " still subject text than thanks that the their them then there these they thing things"
        " this those to today tomorrow tonight two unsent update up us version waiting was we"
        " week were what when whenever which while who will with yes you your yours re afternoon"
        " follow followup monday tuesday wednesday thursday friday saturday sunday january"
        " february march april may june july august september october november december google"
        " googlemail outlook net gov read check give keep paste leave attach add both use look"
        " see change make let put quickly done remember three four five saved made updated"
        " created am pm ok pr et hw id do go dr mr mrs ms vs st status reminder remaining"
        " pending summary todo tip step optional important urgent todos outstanding fyi deadline"
        " prof professor result task fact context goal answer decision plan recap overview"
        " problem question ask final revised caution warning info heads items line move needed"
        " settings steps turn calendar docs drive sheets thank"
    ).split()
)


def _words(text: str) -> set[str]:
    """TEXT's words of two letters or more that could tell one draft from another."""
    import re

    return set(re.findall(r"[^\W_]{2,}", text.lower())) - COMMON


# Who a sentence says an email is for: "send Dr Roe", "to Ann", "Ann is waiting",
# "Ann's reply", "the Ann email", and "to Ann, Bo Roe and Dr Li", but not "to Ann's question".
# A word in capitals (PDF) is no name.
PERSON = r"[A-Z](?![A-Z])\w+(?: [A-Z](?![A-Z])\w+){0,2}"
NAMES = rf"({PERSON}(?:(?:,| and|, and| &) {PERSON})*)"
ADDRESSEE = (
    rf"\b(?i:to|for|send|re-?send) {NAMES}\b(?!')"
    rf"|^\W*{NAMES}(?= (?:is (?:still )?waiting|(?:still )?needs|wants|asked)\b)"
    rf"|\b{NAMES}(?='s (?:reply|e-?mail|draft|follow-?up)\b)"
    rf"|\b(?:[Tt]he|[Yy]our) {NAMES}(?= (?:reply|e-?mail|draft|follow-?up)\b)"
)
# "Ann: unsent", but "School: the reply to Ann" is about Ann.
LABEL = rf"^\W*{NAMES}(?=\W*:)"
# A mailbox named by a word of its address's domain, or by its epistole account.
A_BOX = r"\w+ (?:gmail|drafts|inbox(?:es)?|mailbox(?:es)?|accounts?|mail)\b"
IN_MAILBOX = (
    rf"(?i)\b(?={A_BOX})(\w+)"
    rf"|\b(?:in|from) {WHOSE} (\w+) (?=e-?mail\b)"
)
# "Your Work and personal Gmail", "your Work Gmail and your personal one" name a second.
IN_TWO = (
    rf"(?i)\b(\w+)(?:/|, |,? (?:and|or|&) )(?:(?:in|{WHOSE}) )*(?={A_BOX})"
    rf"|\b{WHOSE} (\w+) ones?\b"
)
# epistole's create_draft names the address behind an account.
CREATED_IN = r"\bcreated in (\S+) \([^@\s]+@([\w.-]+)\)"
IN_DRAFTS = r"(?i)(?<![\w-])(?:in|is|label):drafts?\b"
# "in:drafts OR in:sent" finds mail that was sent too, and its rows do not say which.
OTHER_MAIL = (
    r"(?i)(?<!-)\bin:(?!drafts?\b)|:drafts?\s+OR\b|\bOR\s+\(*(?:in|is|label):drafts?\b"
    r"|\{[^}]*(?:in|is|label):drafts?\b"
)
# A query of which a hit need not match every name.
EITHER = r"\bOR\b|[{|]|(?:^|[\s(])-"
# What a listing says when an account failed, and when it is one page of several.
ERRORS = "errors"
MORE = {"not_shown", "next_page_token", "nextPageToken"}
# Keys of a result that tell about the search, not about a draft.
NOT_A_DRAFT = {ERRORS, "account", "error", *MORE}
# A body may name anyone; its greeting names the reader. Tags are read as line ends.
BODY_HEAD = 2000
GREETING = (
    r"\s*(?:(?i:hello|hi|hey|good (?:morning|afternoon|evening|day)), )?"
    rf"[^,!;:\n]{{0,{GREETING_MAX}}}"
)
BODIES = ("body", "html", "plaintextBody", "htmlBody", "snippet")


def _domain(domain: str) -> set[str]:
    """The words that name a mailbox by its address's DOMAIN. One at gmail.com is personal."""
    return _words(domain) or {"personal"}


def _greeting(body: str) -> str:
    import re

    return re.findall(GREETING, re.sub(r"<[^<>]*>", "\n", body[:BODY_HEAD]))[0]


def _drafts_query(query: str) -> str | None:
    """The rest of an epistole QUERY that searches drafts alone, or None when it does not."""
    import re

    rest, n = re.subn(IN_DRAFTS, " ", query)
    return rest.strip(" ()") if n and not re.search(OTHER_MAIL, query) else None


class Looks:
    """What the calls showed: whole mailboxes, and single drafts by their words."""

    def __init__(self, calls: list[Call], head: bytes) -> None:
        import re

        names = head + json.dumps([call.name for call in calls]).encode()
        # Each connector's list_drafts tool, with the words of its account's domain when known.
        self.accounts = self._accounts(head)
        self.connectors = {m.decode() for m in re.findall(rb'"(mcp__[\w-]+?__list_drafts)"', names)}
        self.connectors |= set(self.accounts)
        found = re.search(rb'"(mcp__[\w-]*epistole__search)"', names)
        self.epistole = found.group(1).decode() if found else ""
        self.everywhere = False
        self.listed: set[str] = set()  # connectors listed whole
        self.aliases: set[str] = set()  # epistole accounts listed whole
        # Each look: the words that name its mailbox (None when any), the words of the drafts it
        # showed, and whether it listed that mailbox whole.
        self.looks: list[tuple[set[str] | None, set[str], bool]] = []
        self.known = set().union(*self.accounts.values())  # words that name a mailbox
        # Each epistole account whose address a call showed, with the words of its domain.
        self.domains = {
            alias.lower(): _domain(domain)
            for call in calls
            for _, text in call.shown
            for alias, domain in re.findall(CREATED_IN, text)
        }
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
            if name.startswith(b"Gmail"):
                tool = "mcp__claude_ai_" + re.sub(r"[^\w-]", "_", name.decode()) + LISTING
                found[tool] = _domain(domain.decode())
        return found

    def _box(self, call: Call) -> set[str] | None:
        """The words that name the mailbox CALL looked at, or None when it may be any."""
        if "epistole" not in call.name:
            return self.accounts.get(call.name.rpartition("__")[0] + LISTING)
        alias = str(call.input.get("account") or "")
        if not alias:  # taken from an id such as "work:r-123"
            ref = str(call.input.get("draft_id") or call.input.get("reply_to"))
            alias = ref.rpartition(":")[0]
        alias = alias.lower()
        return None if alias in ("", "all") else {alias} | self.domains.get(alias, set())

    def _add(self, call: Call) -> None:
        if call.failed:
            if call.name == self.epistole:
                self.epistole = ""  # name another tool in the refusal
            return
        import re

        box = self._box(call)
        self.known |= box or set()
        query = str(call.input.get("query") or "")
        texts = [(key, text) for key, text in call.shown if key not in NOT_A_DRAFT]
        whole = False
        if call.name.endswith(EPISTOLE_SEARCH):
            rest = _drafts_query(query)
            if rest is None:
                return
            if any(key == ERRORS for key, _ in call.shown):
                self.epistole = ""
            elif not rest and not _partial(call):
                whole = True
                self.everywhere |= box is None
                self.aliases |= box or set()
        elif call.name.endswith(LISTING):
            if not query.strip() and not _partial(call):
                whole = True
                self.listed.add(call.name)
        else:  # a draft made or changed is what its input says
            texts = texts + _flatten(call.input)
        words = _words(" ".join(_greeting(t) if key in BODIES else t for key, t in texts))
        if words and not re.search(EITHER, query):
            # epistole's rows do not say who a draft is to, but each fits the query.
            words |= _words(query)
        if words or whole:  # a search that found nothing showed no draft
            self.looks.append((box, words, whole))

    def cover(self, unit: str) -> bool:
        """Whether a look covers UNIT, a sentence that says an email is still to be sent."""
        import re

        if self.everywhere:
            return True
        left = {
            tool
            for tool in self.connectors - self.listed
            if not self.accounts.get(tool, set()) & self.aliases
        }
        if self.connectors and not left:
            return True
        boxes = {"".join(found).lower() for found in re.findall(IN_MAILBOX, unit)}
        second = {"".join(found).lower() for found in re.findall(IN_TWO, unit)}
        named = (boxes | second) & self.known
        near = [look for look in self.looks if look[0] is None or not named or look[0] & named]
        seen = [[whole for box, _, whole in near if name in (box or ())] for name in named]
        if named and all(any(wholes) for wholes in seen):
            return True
        if any(not wholes for wholes in seen) and not any(box is None for box, _, _ in near):
            return False  # "one in your Work drafts and one in your personal ones"
        # "Your Work reply" names a mailbox, not a reader.
        named_to = ["".join(found) for found in re.findall(ADDRESSEE, unit)]
        named_to = named_to or re.findall(LABEL, unit)
        people = [
            _words(person) - self.known - boxes
            for names in named_to
            for person in re.split(r", and |, | and | & ", names)
        ]
        if any(people):
            # Each by the first name or the last; "Ann" is also the start of annroe@example.org.
            shown = set().union(*(words for _, words, _ in near))
            return all(any(w.startswith(tuple(p)) for w in shown) for p in people if p)
        # It names nobody, so it is about the draft just looked at. A list shows many.
        return any(not whole for _, _, whole in near)

    def calls_to_make(self) -> str:
        if self.epistole:
            return f'{self.epistole} with account "all", query "in:drafts" and max_results 50'
        missing = sorted(self.connectors - self.listed)
        if missing:
            return " and ".join(missing) + " with pageSize 50 and no query"
        return "your mail tool that lists the drafts folder, for every mailbox"


def _partial(call: Call) -> bool:
    """Whether a listing shows only some of the drafts it could: a later page, a page with more
    after it, or as many rows from one account as were asked for (epistole says nothing then)."""
    if call.input.get("page_token") or call.input.get("pageToken"):
        return True
    if any(key in MORE for key, _ in call.shown):
        return True
    rows = [text.partition(":")[0] for key, text in call.shown if key == "thread" and text]
    asked = call.input.get("max_results")
    page = min(asked, 50) if isinstance(asked, int) else 10  # as epistole reads it
    return any(rows.count(a) >= page for a in rows)


def reason_for(unit: str, looks: Looks) -> str:
    said = unit if len(unit) <= 160 else unit[:157] + "..."
    return (
        f'phylax {OPTION}: your message says an email still has to be sent ("{said}"), but no '
        "look at the drafts since the user's last message covers it, and they may have sent it "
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
        row = {"guard": OPTION, "reason": why, "session_id": session}
        path = state_home() + "/phylax/sent-drafts.jsonl"
        said = f"{OPTION} could not check a final message; allowed"
        jsonl_log.append(path, "phylax.sent_drafts", "WARN", "unchecked", said, row)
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
    data: object = {}
    try:
        data = json.loads(sys.stdin.buffer.read())
        if data.get("stop_hook_active"):
            return 0  # one refusal a turn, whichever Stop hook made it
        message = data.get("last_assistant_message")
        if not message:
            return 0  # a turn that ended without text
        refused = verdict(message, str(data.get("transcript_path")), time.time())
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
