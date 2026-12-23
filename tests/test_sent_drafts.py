"""check_sent_drafts (hooks/sent_drafts.py, techne#660): a final message that calls an email
unsent needs a look at the drafts since the user's last message. Every person here is invented.
"""

from __future__ import annotations

import io
import json
import pathlib
import re
import sys
import time

import pytest
from conftest import ROOT, hook_env, hook_handlers, load_phylax_hooks, run_hook_handler

OPTION = "check_sent_drafts"
SESSION = "0b8f5a2c-6d1e-4f3a-9c7b-2e4d6f8a1b3c"
NOW = 1_800_000_000.0
HOME = "mcp__claude_ai_Gmail__list_drafts"
WORK = "mcp__claude_ai_Gmail_1a2b3c4d__list_drafts"
SEARCH = "mcp__plugin_epistole_epistole__search"
CREATE = "mcp__plugin_epistole_epistole__create_draft"
ASK = "One thing left for you: send Nadia the reply waiting in your Work Gmail drafts."
ACCOUNTS = (
    "## claude.ai Gmail\nAccount address: pat@gmail.com\nTools for mail.\n\n"
    "## claude.ai Gmail 1a2b3c4d\nAccount address: pat.lee@work.example.edu\nTools for mail."
)


@pytest.fixture
def sd(monkeypatch):
    (module,) = load_phylax_hooks(monkeypatch, "sent_drafts")
    return module


# --- a transcript, as Claude Code writes one ----------------------------------------------


def stamp(ago: float, now: float = NOW) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - ago)) + ".123Z"


def user(content="what is left?", **extra) -> dict:
    row = {"type": "user", "message": {"role": "user", "content": content}}
    return {**row, "origin": {"kind": "human"}, "timestamp": stamp(60), **extra}


def said(text: str, ago: float = 30) -> dict:
    content = [{"type": "text", "text": text}]
    return {"type": "assistant", "timestamp": stamp(ago), "message": {"content": content}}


def call(name: str, ago: float = 30, call_id: str = "toolu_1", **tool_input) -> dict:
    use = {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}
    return {"type": "assistant", "timestamp": stamp(ago), "message": {"content": [use]}}


def result(text: str = "[]", call_id: str = "toolu_1", **extra) -> dict:
    content = [{"type": "text", "text": text}]
    block = {"type": "tool_result", "tool_use_id": call_id, "content": content, **extra}
    return {"type": "user", "message": {"role": "user", "content": [block]}}


def tools(*names: str) -> dict:
    return {
        "type": "attachment",
        "attachment": {"type": "deferred_tools_delta", "addedNames": [*names]},
    }


def accounts(text: str = ACCOUNTS) -> dict:
    return {
        "type": "attachment",
        "attachment": {"type": "mcp_instructions_delta", "addedBlocks": [text]},
    }


def write(path: pathlib.Path, *entries: dict) -> str:
    text = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in entries)
    path.write_text(text, encoding="utf-8")
    return str(path)


@pytest.fixture
def refused(sd, tmp_path):
    """The reason MESSAGE is refused with after ENTRIES, or None."""

    def run(message: str, *entries: dict) -> str | None:
        got = sd.verdict(message, write(tmp_path / "t.jsonl", *entries), NOW)
        return got and got[1]

    return run


# --- the wording --------------------------------------------------------------------------

UNSENT = [
    # The two messages techne#660 is about, with invented names.
    "One thing left for you: Send the conference email. It's in your Work Drafts.",
    "Just one small thing: send Nadia the reply waiting in your Work Gmail drafts.",
    "**Send the reply to Ivo**, then rest.",
    "Today: send Ivo the draft.",
    "- Then send the follow-up.",
    "You can just send the email as it is.",
    "Read the draft, then send it.",
    "The email needs sending.",
    "Sending the reply is the last step.",
    "The reply is yours, whenever you like, to send.",
    "That email is the last thing you have to send.",
    "Your Gmail has two replies there to review and send.",
    "The draft is unsent.",
    "Your reply is not yet sent.",
    "The email hasn't been sent.",
    "The email hasn\u2019t been sent.",
    "The replies aren't sent.",
    "Your Work Drafts now has a short yes to Ivo.",
    "The drafts folder still holds two notes.",
    "The email to Ivo is now ready.",
    "The reply is ready to send.",
    "The follow-up still has to go to Ivo.",
    "The emails must be sent today.",
    "One draft is waiting for you.",
    "There is one email there for you to check and send.",
    "Both drafts look good, ready when you are.",
    "The note is a draft in your Gmail.",
    "I put a draft in Ivo's Work Gmail.",
    "I left the draft in Work Drafts.",
    "Draft in Gmail.",
    # The earlier sentence is about an email, so "it" is one.
    "I wrote an email to Ivo. You should send it today.",
    "When it lands, your question is still a draft in your Work Drafts.",
    "Once you've read it, send the reply.",
    "Both emails look fine, ready to go out.",
    "After lunch, the email to Ivo is not sent.",
    "If he asks, the email is unsent.",
    # A chat message is not mail, but this one is also an email.
    "Email Ivo on what he said on Slack, and send it today.",
    "The Slack summary is a draft in your Gmail.",
    "Open Gmail, then send the Slack draft.",
]
SENT = [
    "All tests pass and the branch is pushed.",
    "Send the form to the office.",
    "Send it when you like.",
    "I'll send the email tomorrow.",
    "He will send you the reply.",
    "Don't send the draft yet.",
    "Do not ever send that reply.",
    "No need to send the email.",
    "You don't need to send the email.",
    "Send me the email.",
    "Just send me the email, and I read it.",
    "Then he can send the reply.",
    "Nothing else about the email needs sending.",
    "Did you send the email?",
    "Nothing in the drafts folder needs you to send it.",
    "Nobody has to look at the draft before sending.",
    "Ivo hopes to send the draft.",
    "Want me to send the reply?",
    "Should I send the email?",
    "Should I look, then send the email?",
    "If you'd like, send the draft to Ivo.",
    "Say yes and send the email.",
    "I could draft an email, then you can send it.",
    "The email will be ready to send tomorrow.",
    "He'll have the reply, ready to send.",
    "It won't be long: the reply is ready to send.",
    "The reply gets in your Gmail as a draft.",
    "Once he answers, a reply is ready to send.",
    "It goes into your Gmail as a draft.",
    "The draft is no longer in your Gmail.",
    "The draft in your Gmail isn't there anymore.",
    "Your drafts folder is empty.",
    "The draft in your Gmail is empty.",
    "The email draft is sent and your drafts are empty in Gmail.",
    "There is no unsent email in your drafts.",
    "Send the LinkedIn reply.",
    "Reply on the pull request, then send it.",
    "The draft report reads well.",
    "He sent the email on Monday.",
    "```\nSend the email.\n```\nDone.",
    "~~~\nSend the email.\n~~~",
    "```\nSend the email.",
    "> Send the email.",
    "The step is named `send the email` in the script.",
    "The mail page is [here](https://example.com/send-the-email-draft).",
    "See https://example.com/is-the-draft-unsent for the mail docs.",
]


@pytest.mark.parametrize("text", UNSENT)
def test_a_message_that_calls_an_email_unsent_is_found(sd, text):
    assert sd.asks(text)


@pytest.mark.parametrize("text", SENT)
def test_other_messages_are_not(sd, text):
    assert sd.asks(text) == []


def test_every_sentence_about_an_unsent_email_is_found_in_order(sd):
    text = (
        "Done.\n- Send the email to Ivo.\n- The tests pass.\nThe draft to Dr. Nadia Roe is unsent."
    )
    assert sd.asks(text) == [
        "- Send the email to Ivo.",
        "The draft to Dr Nadia Roe is unsent.",
    ]


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("One. Two! Three?\n\nFour", ["One.", "Two!", "Three?", "Four"]),
        ('He said "go." Then left.', ['He said "go.', "Then left."]),
        ("Ask Dr. Roe, Mr. Lee vs. No. 4 at 5 p.m. today.", None),
        ("**Bold** and __under__ and `code` stay", ["Bold and under and   stay"]),
        ("a [link](https://x.example/a) b https://x.example/b c", ["a [link] b   c"]),
        ("  ```py\nx\n  ```\nkept", ["kept"]),
        ("  > quoted\nkept", ["kept"]),
        ("\u201cYes\u201d it\u2019s", ['"Yes" it\'s']),
    ],
)
def test_units(sd, text, want):
    got = sd.units(text)
    assert got == want if want else len(got) == 1


def test_a_long_sentence_is_cut(sd):
    assert [len(u) for u in sd.units("x" * 5000)] == [sd.UNIT_MAX]


@pytest.mark.parametrize(
    "text", ["send " * 40_000, "draft " * 40_000, "`" * 90_000, "a, " * 60_000]
)
def test_a_huge_message_stays_fast(sd, text):
    start = time.process_time()
    sd.asks("mail\n" + text)
    assert time.process_time() - start < 2


def test_a_message_without_a_mail_word_compiles_no_pattern(sd, monkeypatch):
    monkeypatch.setattr(sd, "_patterns", lambda: pytest.fail("compiled"))
    assert sd.asks("Send the form.\n" * 100) == []


def test_every_mail_word_passes_the_cheap_gate(sd):
    # A word the pattern knows and the gate does not would never be looked at.
    for word in ("email", "e-mails", "emailed", "mail", "gmail", "drafts", "drafted", "reply"):
        assert sd.asks(f"The {word} is unsent."), word
    for word in ("replies", "follow-up", "follow up", "followups"):
        assert sd.asks(f"The {word.upper()} ARE UNSENT."), word


# --- which calls count --------------------------------------------------------------------


def test_the_two_real_misses_are_refused(refused):
    for message in UNSENT[:2]:
        assert refused(message, tools(HOME, WORK), user(), said("Looking."))


def test_reason_names_the_sentence_and_the_call(refused):
    reason = refused(ASK, tools(SEARCH, HOME, WORK), user())
    assert reason.startswith(f'phylax {OPTION}: your message says an email still has to be sent ("')
    assert ASK in reason
    assert f'Call {SEARCH} with account "all" and query "in:drafts" now, then search Sent' in reason
    assert reason.endswith("just end your turn.")
    assert f"Call {WORK} and {HOME} now" in refused(ASK, tools(WORK, HOME), user())
    assert "Call your mail tool that lists the drafts folder" in refused(ASK, user())


def test_reason_names_only_the_mailbox_still_unlisted(refused):
    reason = refused(
        "Send Nadia the reply.", tools(HOME, WORK), accounts(), user(), call(HOME), result()
    )
    assert f"Call {WORK} now" in reason


def test_a_long_sentence_is_cut_in_the_reason(sd):
    looks = sd.Looks([], b"")
    assert f'("{"x" * 157}...")' in sd.reason_for("x" * 161, looks)
    assert f'("{"x" * 160}")' in sd.reason_for("x" * 160, looks)


LISTED = [
    ("epistole, every account", [call(SEARCH, account="all", query="in:drafts")], True),
    ("epistole, in:draft", [call(SEARCH, account="ALL", query="in:draft")], True),
    ("epistole, is:draft", [call(SEARCH, account="all", query=" is:draft ")], True),
    ("epistole, label", [call(SEARCH, account="all", query="LABEL:drafts")], True),
    ("epistole, that account", [call(SEARCH, account="Work", query="in:drafts")], True),
    ("epistole, another account", [call(SEARCH, account="home", query="in:drafts")], False),
    ("epistole, sent mail", [call(SEARCH, account="all", query="in:sent to:nadia")], False),
    ("epistole, not drafts", [call(SEARCH, account="all", query="nadia -in:drafts")], False),
    ("epistole, no query", [call(SEARCH, account="all")], False),
    ("epistole, that person", [call(SEARCH, account="all", query="in:drafts to:nadia")], True),
    ("epistole, someone else", [call(SEARCH, account="all", query="in:drafts to:ivo")], False),
    ("both connectors", [call(HOME), call(WORK, call_id="toolu_2")], True),
    ("the mailbox named", [call(WORK)], True),
    ("the other mailbox", [call(HOME)], False),
    ("a query for that person", [call(HOME, query="to:nadia@example.edu")], True),
    ("a query for someone else", [call(HOME, query="to:ivo@example.edu")], False),
    ("a blank query", [call(HOME, query="  "), call(WORK, call_id="toolu_2")], True),
    ("threads", [call("mcp__claude_ai_Gmail__search_threads", query="in:drafts nadia")], False),
    ("a draft made for her", [call(CREATE, to=["nadia@example.edu"], subject="Hello")], True),
    ("a draft copied to her", [call(CREATE, to="ivo@example.edu", cc="nadia@x.example")], True),
    ("a draft for someone else", [call(CREATE, to="ivo@example.edu", subject="Hello")], False),
    ("a draft opened", [call("mcp__claude_ai_Gmail__get_draft", draftId="r1")], False),
    ("a draft sent", [call("mcp__plugin_epistole_epistole__send_draft", to="nadia@x.org")], False),
    ("another tool", [call("Bash", command="list_drafts")], False),
    ("nothing", [], False),
]


@pytest.mark.parametrize(("calls", "passes"), [c[1:] for c in LISTED], ids=[c[0] for c in LISTED])
def test_what_counts_as_a_look(refused, calls, passes):
    # The call's result does not matter here: each is done, with an empty list.
    done = [result(call_id=c["message"]["content"][0]["id"]) for c in calls]
    got = refused(ASK, tools(SEARCH, HOME, WORK), accounts(), user(), *calls, *done)
    assert (got is None) == passes, got


def test_a_greeting_and_a_result_name_the_draft_too(refused):
    body = "Good evening Nadia,\n\nIvo asked about the plan."
    made = call(CREATE, reply_to="r1", body=body)
    assert refused(ASK, user(), made, result("saved")) is None
    about_ivo = "Send Quinn the reply to what Ivo asked."
    assert refused(about_ivo, user(), made, result("saved"))  # a body may name anyone
    shown = result("To: Nadia Roe")
    opened = call("mcp__claude_ai_Gmail__get_draft", draftId="r1")
    assert refused(ASK, user(), opened, shown) is None
    assert refused(ASK, user(), call(HOME, query="newer_than:2d"), shown) is None
    found = call(SEARCH, account="all", query="in:drafts newer_than:2d")
    assert refused(ASK, user(), found, shown) is None


@pytest.mark.parametrize(
    "message",
    [
        "It's an unsent reply, with Ivo copied.",
        "This is ready for you to send, email and all, to Ivo.",
        "They are ready: send the two emails to Ivo.",
        "Your reply is ready to send.",
        "Send the reply from your Work Gmail.",
        "The reply is a draft in your Work Drafts.",
        "Send the draft on the Budget to Ivo.",
    ],
)
def test_one_draft_covers_a_sentence_that_names_nobody_or_shares_a_word(refused, message):
    made = call(CREATE, to="nadia@example.edu", subject="Budget plan")
    assert refused(message, user(), made, result("saved")) is None
    assert refused(message, user())


@pytest.mark.parametrize(
    "message",
    [
        "Send Ivo the reply.",
        "Item two is an unsent email to Ivo.",
        "Send the Example reply.",  # the address's domain is everyone's
        "Send the Monday email to Ed Ax Ivo.",
    ],
)
def test_one_draft_does_not_cover_a_sentence_about_another(refused, message):
    made = call(CREATE, to="nadia@example.edu", subject="A plan for Monday")
    assert refused(message, user(), made, result("saved"))


def test_every_unsent_sentence_needs_a_look(refused):
    message = "Send Nadia the reply. Send Ivo the reply."
    made = call(CREATE, to="nadia@example.edu", subject="Hello")
    reason = refused(message, user(), made, result("saved"))
    assert '("Send Ivo the reply.")' in reason


def test_an_account_that_failed_was_not_searched(refused):
    look = call(SEARCH, account="all", query="in:drafts")
    ok = json.dumps({"accounts": {"home": []}})
    bad = json.dumps({"accounts": {"home": []}, "errors": {"work": "not signed in"}})
    assert refused(ASK, user(), look, result(ok)) is None
    assert refused(ASK, user(), look, result(bad))
    # It still showed what it showed.
    named = json.dumps({"accounts": {"home": ["To: Nadia"]}, "errors": {"work": "no"}})
    assert refused(ASK, user(), look, result(named)) is None


def test_a_call_that_failed_is_no_look(refused):
    look = call(SEARCH, account="all", query="in:drafts")
    assert refused(ASK, user(), look, result("no", is_error=True))
    assert refused(ASK, user(), look, result("ok", is_error=False)) is None
    assert refused(ASK, user(), look) is None  # the result is not written yet
    # Another call's error says nothing about this one.
    other = result("no", call_id="toolu_2", is_error=True)
    assert refused(ASK, user(), look, other, result()) is None


def test_a_result_that_cannot_be_read_is_passed_over(refused, sd, tmp_path):
    look = call(SEARCH, account="all", query="in:drafts")
    blocks = ["tool_result", {"type": "tool_result", "tool_use_id": "x"}]
    odd = {"type": "user", "toolUseResult": "toolu_1", "message": {"content": blocks}}
    assert refused(ASK, user(), look, odd, result("no", is_error=True))
    path = tmp_path / "cut.jsonl"
    write(path, user(), look, result("no", is_error=True))
    cut = b'{"type":"user","x":"tool_result","id":"toolu_1", CUT\n'
    path.write_bytes(path.read_bytes() + cut + b'{"tool_result":"toolu_1"}\n' + b'"tool_result"\n')
    assert sd.verdict(ASK, str(path), NOW)


def test_an_old_look_does_not_count(refused, sd):
    fresh, old = sd.FRESH_SEC - 5, sd.FRESH_SEC + 5
    for ago, passes in ((fresh, True), (old, False)):
        look = call(SEARCH, ago, account="all", query="in:drafts")
        got = refused(ASK, user(), look, result(), said("Working.", 1))
        assert (got is None) == passes, ago


def test_a_call_without_a_time_counts(refused):
    look = call(SEARCH, account="all", query="in:drafts")
    del look["timestamp"]
    assert refused(ASK, user(), look, result()) is None


def test_a_subagents_call_does_not_count(refused):
    look = {**call(SEARCH, account="all", query="in:drafts"), "isSidechain": True}
    assert refused(ASK, user(), look, result())


def test_a_call_with_an_odd_shape_is_no_look(refused):
    look = call(SEARCH)
    look["message"]["content"][0]["input"] = "in:drafts"
    unnamed = call(SEARCH)
    del unnamed["message"]["content"][0]["name"]
    text = {"type": "assistant", "message": {"content": "in:drafts"}}
    gone = {"type": "assistant", "message": None}
    assert refused(ASK, user(), look, unnamed, text, gone, {"type": "assistant"})


def test_the_connectors_come_from_the_calls_when_the_start_names_none(refused):
    # Both mailboxes in use, and only one listed whole.
    narrow = call(WORK, query="to:ivo", call_id="toolu_2")
    assert refused("Send Nadia the reply.", user(), call(HOME), result(), narrow)
    assert refused("Send Nadia the reply.", user(), call(HOME), result()) is None


@pytest.mark.parametrize(
    ("domain", "message", "passes"),
    [
        ("work.example.edu", "Send Nadia the Work reply.", True),
        ("work.example.edu", "Send Nadia the Example reply.", True),
        ("work.example.edu", "Send Nadia the edu reply.", False),
        ("gmail.com", "Send Nadia the reply from Gmail.", False),
        ("ab.example.org", "Send Nadia the ab reply.", False),
    ],
)
def test_a_mailbox_is_named_by_its_domain(refused, domain, message, passes):
    where = ACCOUNTS.replace("work.example.edu", domain)
    got = refused(message, tools(HOME, WORK), accounts(where), user(), call(WORK), result())
    assert (got is None) == passes


# --- where the user's last message is -----------------------------------------------------

LOOK = [call(SEARCH, account="all", query="in:drafts"), result()]
QUEUED = {"type": "queued_command", "prompt": "and now?", "commandMode": "prompt"}
TYPED = [
    ("typed", user("I sent it")),
    ("typed, an older version", {"type": "user", "message": {"content": "I sent it"}}),
    ("a slash command", user("<command-name>/mail</command-name>")),
    ("blocks", user([{"type": "text", "text": "I sent it"}])),
    ("an image", user([{"type": "image", "source": {}}])),
    (
        "after a reminder",
        user([{"text": "<system-reminder>x</system-reminder>"}, {"text": "I sent it"}]),
    ),
    ("queued", {"type": "attachment", "attachment": {**QUEUED, "origin": {"kind": "human"}}}),
    ("queued, no origin", {"type": "attachment", "attachment": QUEUED}),
    ("queued, blocks", {"type": "attachment", "attachment": {**QUEUED, "prompt": [{"text": "x"}]}}),
]
WRITTEN = [
    ("a tool result", result("x", call_id="toolu_9")),
    ("a compaction summary", user("This session is being continued", isCompactSummary=True)),
    ("hook feedback", user("Stop hook feedback:\nx", isMeta=True)),
    ("hook feedback, unmarked", user("Stop hook feedback:\nx")),
    ("a notification", user("x", origin={"kind": "task-notification"})),
    ("a notification, unmarked", user(" <task-notification>x</task-notification>")),
    ("command output", user("<local-command-stdout>x</local-command-stdout>")),
    ("a reminder", user([{"type": "text", "text": "<system-reminder>x</system-reminder>"}])),
    ("an interrupt", user([{"type": "text", "text": "[Request interrupted by user]"}])),
    ("another session", user("x", isMeta=True, origin={"kind": "peer"})),
    ("a subagent's prompt", user("x", isSidechain=True)),
    ("queued notification", {"type": "attachment", "attachment": {**QUEUED, "isMeta": True}}),
    (
        "a queued task",
        {"type": "attachment", "attachment": {**QUEUED, "commandMode": "task-notification"}},
    ),
    (
        "a queued peer",
        {"type": "attachment", "attachment": {**QUEUED, "origin": {"kind": "peer"}}},
    ),
    ("another attachment", {"type": "attachment", "attachment": {"type": "queued_command_x"}}),
    ("an odd attachment", {"type": "attachment", "attachment": "queued_command"}),
    ("Claude", said("Your last user message.")),
    ("a user line without a message", {"type": "user", "message": None}),
    ("a user line without text", user(None)),
    ("a list", [{"type": "user"}]),
    ("system text", {"type": "system", "content": '"user"'}),
]


@pytest.mark.parametrize("entry", [t[1] for t in TYPED], ids=[t[0] for t in TYPED])
def test_a_look_before_the_users_message_does_not_count(refused, entry):
    assert refused(ASK, user(), *LOOK, entry, said("Noted."))
    assert refused(ASK, entry, *LOOK, said("Noted.")) is None


@pytest.mark.parametrize("entry", [w[1] for w in WRITTEN], ids=[w[0] for w in WRITTEN])
def test_a_look_before_a_line_claude_code_wrote_still_counts(refused, entry):
    assert refused(ASK, user(), *LOOK, entry, said("Noted.")) is None


# --- reading the transcript from its end ----------------------------------------------------


@pytest.mark.parametrize("block", [1, 7, 64, 1000, 1 << 20])
def test_lines_from_the_end_whatever_the_block(sd, monkeypatch, block):
    monkeypatch.setattr(sd, "BLOCK", block)
    data = "".join(f"line {i} {'é' * (i % 9)}\n" for i in range(40)).encode() + b"tail"
    got = list(sd.lines_from_end(io.BytesIO(data), len(data)))
    assert got == data.split(b"\n")[::-1]


def test_only_the_tail_is_read_and_its_cut_line_dropped(sd, monkeypatch):
    monkeypatch.setattr(sd, "BLOCK", 4)
    monkeypatch.setattr(sd, "TAIL_MAX", 10)
    data = b"aaaa\nbbbb\ncccc\ndddd"
    assert list(sd.lines_from_end(io.BytesIO(data), len(data))) == [b"dddd", b"cccc"]


def test_a_look_past_the_tail_is_not_seen(refused, sd, monkeypatch):
    monkeypatch.setattr(sd, "TAIL_MAX", 5000)
    filler = [said("x" * 400) for _ in range(20)]
    assert refused(ASK, user(), *LOOK, *filler)


def test_a_long_transcript_is_read_from_its_end(sd, tmp_path):
    path = tmp_path / "long.jsonl"
    filler = json.dumps(said("x" * 2000)) + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(tools(HOME, WORK)) + "\n" + filler * 30_000)  # about 65 MB
        fh.write("".join(json.dumps(e) + "\n" for e in (user(), *LOOK, said("Noted."))))
    start = time.process_time()
    assert sd.verdict(ASK, str(path), NOW) is None
    assert time.process_time() - start < 1
    assert HOME in sd.verdict(ASK, str(path), NOW + 3600)[1]  # the start names the connectors


def test_a_line_cut_by_a_crash_is_skipped(sd, tmp_path):
    path = tmp_path / "t.jsonl"
    write(path, user(), *LOOK)
    path.write_bytes(path.read_bytes() + b'{"type":"user","message":{"content":"I se')
    assert sd.verdict(ASK, str(path), NOW) is None


@pytest.mark.parametrize("text", ["", "\n\n", "not json\n", '{"type":"summary"}\n', '"user"\n'])
def test_a_transcript_without_messages_cannot_be_read(sd, tmp_path, text):
    path = tmp_path / "t.jsonl"
    path.write_text(text)
    with pytest.raises(ValueError, match="the transcript holds no messages"):
        sd.verdict(ASK, str(path), NOW)


def test_a_transcript_of_one_result_can_be_read(refused):
    assert refused(ASK, result())


# --- the hook -----------------------------------------------------------------------------


def live(*entries: dict) -> list[dict]:
    """ENTRIES with their times moved to the real clock, as a hook process reads them."""
    out = []
    for entry in entries:
        if "timestamp" in entry:
            entry = {**entry, "timestamp": stamp(30, time.time())}
        out.append(entry)
    return out


@pytest.fixture
def stop(tmp_path):
    """Run the hooks.json Stop handler, as Claude Code does."""
    (handler,) = [h for h in hook_handlers("phylax", "Stop") if "sent_drafts.py" in h["command"]]

    def run(stdin, *, on=(OPTION,)):
        env = hook_env(on, HOME=str(tmp_path), XDG_STATE_HOME=str(tmp_path / "state"))
        text = stdin if isinstance(stdin, str) else json.dumps(stdin)
        return run_hook_handler("phylax", handler, text, env, cwd=tmp_path)

    return run


@pytest.fixture
def payload(tmp_path):
    def make(message=ASK, entries=(), **extra) -> dict:
        path = write(tmp_path / "session.jsonl", *live(tools(HOME, WORK), user(), *entries))
        return {
            "session_id": SESSION,
            "transcript_path": path,
            "cwd": str(tmp_path),
            "hook_event_name": "Stop",
            "stop_hook_active": False,
            "last_assistant_message": message,
            **extra,
        }

    return make


def rows(tmp_path, name: str) -> list[dict]:
    log = tmp_path / "state" / "phylax" / name
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_the_hook_refuses_with_a_json_decision_and_logs_it(stop, payload, tmp_path):
    proc = stop(payload())
    assert (proc.returncode, proc.stderr) == (0, "")
    decision = json.loads(proc.stdout)
    assert set(decision) == {"decision", "reason"} and decision["decision"] == "block"
    assert f"Call {WORK} and {HOME} now" in decision["reason"]
    (row,) = rows(tmp_path, "denied-calls.jsonl")
    assert (row["event"], row["guard"], row["session_id"]) == ("deny", OPTION, SESSION)
    assert row["command"] == ASK and row["reason"] == decision["reason"]
    # A refused stop has no next call to pair with.
    waiting = tmp_path / "state" / "phylax" / "pending-denials"
    assert not waiting.exists() or not list(waiting.iterdir())
    assert rows(tmp_path, "sent-drafts.jsonl") == []


@pytest.mark.parametrize(
    "case",
    ["off", "already refused", "looked", "no mail words", "no message", "null message"],
)
def test_the_hook_says_nothing(stop, payload, tmp_path, case):
    stdin = {
        "off": payload,
        "already refused": lambda: payload(stop_hook_active=True),
        "looked": lambda: payload(entries=LOOK),
        "no mail words": lambda: payload("All done.", transcript_path="/nowhere"),
        "no message": lambda: {**payload(), "last_assistant_message": ""},
        "null message": lambda: payload(None),
    }[case]()
    proc = stop(stdin, on=() if case == "off" else (OPTION,))
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"transcript_path": "/nowhere/t.jsonl"}, "FileNotFoundError"),
        ({"transcript_path": None}, "FileNotFoundError"),
        ({"transcript_path": "/"}, "IsADirectoryError"),
        ({"last_assistant_message": ["Send the email."]}, "AttributeError"),
    ],
)
def test_input_the_hook_cannot_read_is_allowed_and_logged(stop, payload, tmp_path, change, said):
    proc = stop({**payload(), **change})
    assert (proc.returncode, proc.stdout) == (0, "")
    assert proc.stderr.startswith(f"phylax {OPTION}: cannot check the message ({said}: ")
    assert proc.stderr.endswith("; allowed\n") and "Traceback" not in proc.stderr
    (row,) = rows(tmp_path, "sent-drafts.jsonl")
    assert (row["event"], row["guard"], row["session_id"]) == ("unchecked", OPTION, SESSION)
    assert f"phylax {OPTION}: {row['reason']}; allowed\n" == proc.stderr
    assert rows(tmp_path, "denied-calls.jsonl") == []


@pytest.mark.parametrize("stdin", ["", "{", "[]", "null", "3", '"x"'])
def test_input_that_is_not_a_hook_call_is_allowed_and_logged(stop, tmp_path, stdin):
    proc = stop(stdin)
    assert (proc.returncode, proc.stdout) == (0, "")
    assert "cannot check the message" in proc.stderr and "Traceback" not in proc.stderr
    (row,) = rows(tmp_path, "sent-drafts.jsonl")
    assert row["session_id"] is None


def test_a_log_that_cannot_be_written_changes_nothing(stop, payload, tmp_path):
    (tmp_path / "state").write_text("a file, not a folder")
    refusal = stop(payload())
    assert json.loads(refusal.stdout)["decision"] == "block" and refusal.returncode == 0
    allowed = stop(payload(transcript_path="/nowhere"))
    assert (allowed.returncode, allowed.stdout) == (0, "")
    assert "Traceback" not in refusal.stderr + allowed.stderr


def test_a_logger_that_breaks_changes_nothing(sd, payload, monkeypatch, capsys):
    broken = type(sys)("broken")  # has none of the names the hook imports
    monkeypatch.setitem(sys.modules, "denial_log", broken)
    monkeypatch.setitem(sys.modules, "jsonl_log", broken)
    for change in ({}, {"transcript_path": "/nowhere"}):
        text = json.dumps({**payload(), **change}).encode()
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text)))
        assert sd.main() == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["decision"] == "block" and "allowed" in out.err


def test_the_option_is_described_as_the_hook_reads_it(sd):
    manifest = ROOT / "plugins" / "phylax" / ".claude-plugin" / "plugin.json"
    assert sd.OPTION in json.loads(manifest.read_text())["userConfig"]
    docs = (ROOT / "docs" / "configuration.md").read_text()
    (section,) = re.findall(r"\n## Check sent drafts\n(.*?)\n## ", docs, re.S)
    assert f"at most {sd.FRESH_SEC // 60} minutes old" in section
    assert f"last {sd.TAIL_MAX >> 20} MB" in section
