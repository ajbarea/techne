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
from conftest import (
    ROOT,
    assert_log_line,
    hook_env,
    hook_handlers,
    load_phylax_hooks,
    run_hook_handler,
)

OPTION = "check_sent_drafts"
SESSION = "0b8f5a2c-6d1e-4f3a-9c7b-2e4d6f8a1b3c"
NOW = 1_800_000_000.0
HOME = "mcp__claude_ai_Gmail__list_drafts"
WORK = "mcp__claude_ai_Gmail_1a2b3c4d__list_drafts"
SEARCH = "mcp__plugin_epistole_epistole__search"
CREATE = "mcp__plugin_epistole_epistole__create_draft"
UPDATE = "mcp__plugin_epistole_epistole__update_draft"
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
    "The email has not yet been sent.",
    "You haven't sent Nadia the reply yet.",
    "The reply to Nadia hasn't gone out yet.",
    "Don't forget to send Nadia the email.",
    "The email to Nadia is saved as a draft.",
    "Your email to Ivo is still a draft.",
    "The reply to Nadia is still sitting in drafts.",
    "You didn't send Nadia the reply.",
    "You never sent the reply.",
    "The email to Ivo never went out.",
    "Your reply never got sent.",
    "The email to Ivo has never been sent.",
    "The email to Nadia still needs to go out.",
    "The email to Nadia still has to be sent.",
    "You will need to send the email to Nadia.",
    "You'll still have to send the email to Nadia.",
    "The reply to Ivo is still in draft.",
    "The reply to Ivo remains a draft.",
    "The Slack summary is a draft in your Work Drafts.",
    "Send Nadia the reply today and she'll have it before the meeting.",
    "The email is ready to send, and he will like it.",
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
    "I can send the email. Your reply to Ivo is unsent.",
    "Want me to send the email? Your reply to Ivo is unsent.",
    "I wrote Nadia an email. It covers the budget. You should send it today.",
    "The reply to Nadia is drafted. If it looks good, send it.",
    "I wrote an email to Ivo. You should send it today.",
    "When it lands, your question is still a draft in your Work Drafts.",
    "Once you've read it, send the reply.",
    "| 2 | Send Nadia the reply | today |",
    "| 1 | Nadia will be out Friday | Send her the reply |",
    "Both emails look fine, ready to go out.",
    "After lunch, the email to Ivo is not sent.",
    "If you'd like, send the draft to Ivo.",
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
    "If a line of the email feels off, send it to me.",
    "Any email comes to you as a draft.",
    "He hasn't sent a reply since.",
    # "it" points back only at an email named before.
    "Send it when you like. The email went out.",
    "Nothing in the drafts folder needs you to send it.",
    # Only "send it" points back, not every word that waits.
    "The email went out. The form is still waiting for you.",
    "I opened the draft in Gmail.",
    "Nobody has to look at the draft before sending.",
    "Ivo hopes to send the draft.",
    "Want me to send the reply?",
    "Should I send the email?",
    "Should I look, then send the email?",
    "Say yes and send the email.",
    "I could draft an email, then you can send it.",
    "The email will be ready to send tomorrow.",
    "He'll have the reply, ready to send.",
    "It won't be long until the reply is ready to send.",
    "The reply gets in your Gmail as a draft.",
    "Once he answers, a reply is ready to send.",
    "It goes into your Gmail as a draft.",
    "The newsletter email is in your Gmail.",
    "The draft is no longer in your Gmail.",
    "The draft in your Gmail isn't there anymore.",
    "Your drafts folder is empty.",
    "The draft in your Gmail is empty.",
    "The email draft is sent and your drafts are empty in Gmail.",
    "There is no unsent email in your drafts.",
    "There are no unsent emails.",
    "No emails need sending.",
    "Your email to Nadia went out at 4:02, so there is nothing left to send.",
    "He will need to send the email.",
    "You can't send the email from here.",
    "You cannot send the email from here.",
    "Never send the email twice.",
    "You will not send the email twice.",
    "Be careful not to send the email twice.",
    "You needn't send the email.",
    "No drafts are waiting to be sent.",
    "The notes in drafts of the paper have a reply.",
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


# Each word of the patterns' lists, in a sentence that no other word decides.
VERBS = "send|resend|hit send|press send|click send"
WHOSE = "your|my|his|her|their|the|Ivo's"
WORDS = [
    ("The {} is now ready.", "email|mail|gmail|draft|reply|follow-up|follow up", True),
    ("The {} are ready.", "emails|mails|drafts|replies|follow-ups|gmail", True),
    ("What he {} is all ready.", "emailed|drafted", True),
    ("The note is a draft in {} work drafts.", WHOSE, True),
    (
        "{} finally send Ivo the reply.",
        "Please|Just|Then|So|Now|And|Or|Next|First|Also|Today|Tomorrow|You|Only|Still|Can|Could"
        "|Should|May|Might|Must|Need to|Needs to|Have to|Want to|Friday|Well,|Yes: now",
        True,
    ),
    ("Finally {} the reply.", VERBS, True),
    (
        "The reply to Ivo, check all {} send it.",
        "and|then|just|please|to|or|so|you|otherwise",
        True,
    ),
    ("Check the reply to Ivo and {}.", VERBS, True),
    ("Check the reply to Ivo, {}.", VERBS, True),
    ("Don't forget to {} the reply.", "send|resend|re-send", True),
    ("Sending {} reply is the last step.", "the|it, that|this|them the|your|that", True),
    ("The emails {} been sent.", "haven't|have not|have not yet", True),
    ("The email {} been sent.", "hasn't|has not|hasn't yet", True),
    ("The emails {}n't sent.", "have|are|were", True),
    ("The email {}n't sent.", "is|was", True),
    ("The email has{} gone out.", "n't| not|n't yet", True),
    ("The {} to Ivo is still a draft.", "email|reply|follow-up", True),
    (
        "The reply to Ivo {} a draft.",
        "is saved as|was left as|sits as|waits as|is still|is only|is just|remains",
        True,
    ),
    ("You {} the reply.", "didn't send|did not send|never sent", True),
    ("The reply never {}.", "went out|got sent", True),
    ("Your drafts {} two notes.", "have|hold|now have|already have|also have|still have", True),
    ("The two replies {} to go.", "still need|still have|still", True),
    ("The reply still {} to go.", "needs|has", True),
    ("The reply {} be sent.", "is to|must|should|must still", True),
    ("The reply is waiting {} eyes.", "for your|on your", True),
    ("The reply is waiting {}.", "for you|on you", True),
    ("The reply is {} to go.", "ready for him|waiting for him|there for him|yours", True),
    ("The reply is there for him to {}.", "check and go|go", True),
    ("The reply: ready {} you are.", "when|whenever", True),
    (
        "Two notes {} in Drafts, both drafts.",
        "are|still|waiting|wait|sit|sitting|ready|left|put|saved|remain|have places|moved",
        True,
    ),
    ("One note {} in Drafts, a draft.", "is|waits|sits|remains|has a place", True),
    ("There{} one in Drafts, a draft.", "'s", True),
    ("The notes are in Gmail, {}.", "drafts|a draft each|drafted", True),
    ("I {} drafts in Gmail.", "wrote|drafted two", True),
    ("{} in Gmail, one draft.", "Draft|The draft|Your reply|E-mail|A reply|Email", True),
    ("There are no {} left.", "unsent notes, or drafts", False),
    ("No {} are waiting to be sent.", "emails|drafts|replies", False),
    ("No replies {} to send.", "are there|left|waiting|need you", False),
    ("No email {} sending.", "needs", False),
    ("There is nothing {}to send in the email.", "|left |else |more ", False),
    ("The unsent note is {} drafts.", "no longer in|gone from", False),
    ("The unsent note {} drafts.", "isn't in|is not in|shows none in", False),
    ("The unsent note is gone, {} is empty.", "Drafts|your Gmail", False),
    ("The unsent note isn't there, drafts {}.", "are empty|hold it no more, not anymore", False),
    ("I did{} it, the reply is in your Gmail drafts.", "n't send| not touch|n't change", True),
    (
        "The reply was{} and sits in your Drafts.",
        "n't sent|n't yet sent| not sent",
        True,
    ),
    ("I didn't {} the reply in your Drafts, so it's unsent.", "send", True),
    ("Don't forget {} in your Drafts.", "the reply|to send the reply|the reply to Nadia", True),
    (
        "I {} the draft in your Gmail, so it is ready to send.",
        "haven't changed|did not touch",
        True,
    ),
    ("{} in your Gmail drafts.", "Don't miss the reply waiting", True),
    ("The unsent reply is not {}in your Drafts.", "|there |left |anywhere |waiting ", False),
    ("{} unsent reply to Ivo in your Drafts.", "There is no|No", False),
    ("There is no {} to Ivo in your Drafts, unsent.", "new reply|reply|draft|email|e-mail", False),
    ("The draft is {} your Gmail.", "gone from|no longer in", False),
    (
        "There is {} in your Drafts, unsent.",
        "nothing|none|nothing left|nothing is|nothing is waiting",
        False,
    ),
    ("There is no reply to Ivo in your {}, unsent.", "Gmail|Work Gmail", False),
    ("I don't see the unsent reply in your {}.", "Drafts|Work Drafts", False),
    ("I do{} the unsent reply in your Gmail.", "n't see| not see|n't find", False),
    ("The reply is {} sent, in your Drafts.", "not|not yet|not yet been", True),
    ("The reply hasn't {}, it is in your Drafts.", "gone out|been sent|yet been sent", True),
    ("{} send the email from here.", "Don't|Do not|Never|You cannot|No need to", False),
    (
        "You {} just send the email.",
        "should not|must never|cannot|shouldn't|have no need to",
        False,
    ),
    ("Don't {} the email.", VERBS, False),
    # Each "send" is judged by its own words.
    ("When the reply is there to {}, please send it.", "send|check and send", True),
    ("I can't send email from here, so {} the reply to Nadia yourself.", "please send|send", True),
    ("I didn't send the reply to Nadia, so {} it when you're ready.", VERBS, True),
    ("Send the reply to Nadia so {} the form.", "she can send|they send|he can send", True),
    ("Then {} can send the email.", "I|we|he|she|they|who|it", False),
    ("Then {} just send the email.", "I|we|he|she|they|who", False),
    ("Then he{} then send the email.", "| can| could|'d", False),
    ("Then it{} then send the email.", " can| could", False),
    ("Then he can {} the email.", VERBS, False),
    ("If they pass, I push{} send the email.", "| and", False),
    ("When it ends, a reply is there for you {}.", "to send|to check and go", False),
    ("Review it and {} the reply.", VERBS, True),
    ("Then send {} the email.", "me|us|you|back", False),
    ("Any question on the email: send {} me.", "to|it to|them to", False),
    ("Any question on the email: {} me it.", VERBS, False),
    ("Did {} send the email?", "you|I|we", False),
    ("Did you just send the email?{}", "", False),
    ("{} in the email needs you to send it.", "Nothing|No one|Nobody", False),
    ("Nothing in the email needs you to {}.", VERBS, False),
    ("Nothing in the email needs {}.", "sending", False),
    ("Ivo {} to send the email.", "hopes|plans|asks|asked|is, says the plan, the plan is", False),
    ("Ann told {} to send the email.", "him|her|them", False),
    ("Ann told him to {} the email.", VERBS, False),
    ("Do you {} me to say that the email is unsent?", "want|like", False),
    ("{} I say that the email is unsent?", "Should|Shall|Can|Could", False),
    ("Say {} and the email is ready to go.", 'the word|yes|"go"', False),
    ("I{} draft it, an email ready to go.", " can| could|'d", False),
    ("I can {} it, an email ready to go.", "draft|write|put|save|type|check", False),
    # An offer after the claim leaves it a claim.
    ("The reply is still in your Drafts, {} send it?", "want me to|should I", True),
    ("The email is unsent; {}.", "say yes and it goes|I can check it again", True),
    ("He{} like it: the email is unsent, he says.", "'ll| will| would", True),
    ("Tomorrow he{} see the email ready to go.", "'ll| will| would", False),
    ("Tomorrow he won't see the email ready to go.{}", "", False),
    (
        "You{} to send the email.",
        "'ll need| will need| will have| will just need|'ll just need",
        True,
    ),
    ("Tonight it {} Gmail, ready to go.", "goes into|goes in|lands in|gets in", False),
    ("{} he answers, the email is ready.", "When|After|If|Once", False),
    ("{} it looks good, send the email.", "When|After|If|Once", True),
    ("If it looks good, {} send the email.", "then|please|just", True),
    ("If it looks good, {} the reply.", VERBS, True),
    (
        "If it looks good, {} send the reply to Nadia.",
        "you can|go ahead and|feel free to",
        True,
    ),
    # A word in one clause does not excuse another.
    ("You{} it in your Gmail drafts, ready to send.", "'ll find|'ll see| will find", True),
    (
        "I won't send email myself{} the reply waits in your Drafts.",
        ", so|, but|;|:| -| \u2014",
        True,
    ),
    ("I won't send email myself{} the reply to Nadia.", "; send| \u2014 send| - send|: send", True),
    ("Nadia will be out Friday, {} her the reply today.", "send|please send|just send", True),
    ("Since she will be away, {} the reply today.", VERBS, True),
    ("The reply won't go out until you {} it.", VERBS, True),
    ("You should {} send the reply.", "also|now|probably", True),
    ("The replies are {} ready for you.", "now|all|drafted and", True),
    ("Ivo {} send the reply.", "can|should|must", False),
    (
        "You{} send the reply to Nadia.",
        "'ll want to|'ll need to|'ll have to| will still have to",
        True,
    ),
    ("I'll keep the draft as it is, and you can {} it.", VERBS, True),
    ("I'll {} the draft in your Gmail for you to send.", "leave", True),
    ("The draft will {} in your Gmail drafts.", "stay|wait", True),
    ("The draft {} just stay in your Gmail drafts, ready to send.", "will", False),
    ("The {} will need to be sent today.", "email|e-mail|reply|draft|follow-up", True),
    ("The reply is done; it'll {} to be sent today.", "need|have|still need", True),
    ("The reply is done and you'll {} need to open it and send it.", "just|probably first", True),
    ("Ivo{} need to open the email and send it.", "'ll| will", False),
    ("Then I{} have to open the email and send it.", "'ll| will", False),
    (
        "I'll keep the draft and you {} send it.",
        "can|could|should|must|may|might|will|still can",
        True,
    ),
    ("I'll keep the draft and you{} send it.", "| just|'ll| need to| have to| want to", True),
    ("I'll write the email so you {} send it.", "can|could|just", False),
    ("The draft is done and you'll {} open it and send it.", "need to|have to|want to", True),
    ("The draft is done and you{} need to open it and send it.", "'ll| will", True),
    ("The draft is done and you'll need to open it and {} it.", VERBS, True),
    ("You'll need to open the draft{} I'll send it.", ";|:|.", False),
    (
        "The {} good to go.",
        "email is|e-mails are|mail is|replies are|reply is|draft is all|follow-up is",
        True,
    ),
    ("I can't send emails, so you{} send it.", "'ll need to| will have to|'ll want to", True),
    ("I'll write the email so you {} send it.", "need to|have to", True),
    ("I can write another; {} the reply to Nadia.", VERBS, True),
    ("I can draft another, but the email to Nadia is {}.", "ready to send|unsent", True),
    ("Once he answers, the reply is ready to send{} the form is still open.", ";|:", False),
    ("You'll {} the draft in your Gmail.", "find", True),
    ("The reply to Nadia is unsent{} the old one is no longer in your drafts.", ";|:| -", True),
    ("The form is still open{} I'll have the email ready to send.", ";|:| -", False),
    ("I drafted the reply to Nadia and saved it {} Drafts.", "to your|in your", True),
    ("I won't send it (the reply is in your {}).", "Drafts|Gmail drafts", True),
    ("Ann will be back Monday, and {} ready to send.", "the reply is|your email is", True),
    (
        "Ann will write, and {} ready to send.",
        "it is an email|both emails are|two emails are",
        True,
    ),
    ("Ann will get back to you about the reply, {} ready to send.", "and it is", True),
    ("Ann will write the email, and leave it ready to send.{}", "", False),
    ("The reply is not in your Sent folder{} it is unsent.", ", so|;", True),
    ("I found no reply to Ivo in your Gmail, so please {} the draft.", "send", True),
    ("No unsent reply to Ivo in your Drafts, but the one to Nadia is ready to {}.", "send", True),
    ("I drafted the reply to Nadia{}send it when you're ready.", "; |: |, | - | \u2013 | (", True),
    ("If you'd like to change it, the reply is in your {}.", "Gmail drafts|Drafts", True),
    ("If he agrees, I'll fix it, then send the email.{}", "", False),
    ("Nadia will need the reply today, so {} it.", VERBS + "|please send|just send", True),
    ("{} you are back, the email is ready.", "When|After|If|Once", True),
    (
        "The reply on {} is ready.",
        "Discord|LinkedIn|WhatsApp|Slack|Telegram|a text message|the DM|OSF|GitHub|the issue"
        "|the PR|the pull request|the survey",
        False,
    ),
    (
        "Send Nadia the reply about the {}.",
        "Discord call|LinkedIn page|WhatsApp group|Slack thread|Telegram bot"
        "|text message|DM|OSF page|GitHub login|billing issue|PR|pull request|survey",
        True,
    ),
    ("Send Nadia the reply about it {} Slack.", "on|in|via", False),
    ("The email is ready to {}.", "print|read", False),
    ("The {} about the PR is ready.", "email|e-mail|Gmail note", True),
    ("The {} about the PR are ready.", "emails", True),
    ("What he {} about the PR is ready.", "emailed", True),
    ("The reply hasn't {} and sits in your Drafts.", "been sent|yet been sent|gone out", True),
    ("The email is short now. It{} unsent.", "'s| is|'s still", True),
    ("The email is short now. It's {}.", "not sent", True),
    ("Two notes for the email: 1) {} it 2) rest.", VERBS, True),
    ("The email is long. {} it now.", "Send|Resend|Re-send", True),
]


@pytest.mark.parametrize(
    ("text", "unsent"),
    [(form.format(word), unsent) for form, words, unsent in WORDS for word in words.split("|")],
)
def test_each_word_of_the_patterns_counts(sd, text, unsent):
    assert bool(sd.asks(text)) == unsent


def test_every_sentence_about_an_unsent_email_is_found_in_order(sd):
    text = (
        "Done.\n- Send the email to Ivo.\n- The tests pass.\nThe draft to Dr. Nadia Roe is unsent."
    )
    assert sd.asks(text) == [
        "- Send the email to Ivo.",
        "The draft to Dr Nadia Roe is unsent.",
    ]
    # A sentence that is passed over hides none of those after it.
    for other in ("Send the Slack reply.", "Want me to send the email?", "The email is out."):
        assert sd.asks(f"{other} Send the email to Ivo.") == ["Send the email to Ivo."]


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
    "text", ["send " * 40_000, "draft " * 40_000, "`" * 90_000, "a, " * 60_000, "[x](" * 40_000]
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
    assert reason == (
        f'phylax {OPTION}: your message says an email still has to be sent ("{ASK}"), but no look '
        "at the drafts since the user's last message covers it, and they may have sent it "
        f'already. Call {SEARCH} with account "all", query "in:drafts" and max_results 50 now, '
        "then search Sent for that person. If it was sent, tell the user your message was wrong; "
        "if it is still a draft, say you checked. If you have no mail tool, say you could not "
        "check. If that sentence is not about an email, just end your turn."
    )
    assert f"Call {WORK} and {HOME} with pageSize 50 and no query now" in refused(
        ASK, tools(WORK, HOME), user()
    )
    assert "Call your mail tool that lists the drafts folder" in refused(ASK, user())


def test_reason_names_only_the_mailbox_still_unlisted(refused):
    reason = refused(
        "Send Nadia the reply.", tools(HOME, WORK), accounts(), user(), call(HOME), result()
    )
    assert f"Call {WORK} with pageSize 50" in reason


def test_a_long_sentence_is_cut_in_the_reason(sd):
    looks = sd.Looks([], b"")
    assert f'("{"x" * 157}...")' in sd.reason_for("x" * 161, looks)
    assert f'("{"x" * 160}")' in sd.reason_for("x" * 160, looks)


LISTED = [
    ("epistole, every account", [call(SEARCH, account="all", query="in:drafts")], True),
    ("epistole, in:draft", [call(SEARCH, account="all", query="IN:draft")], True),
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
    ("epistole, that account", [call(SEARCH, account="work", query="in:drafts nadia")], True),
    ("epistole, one letter", [call(SEARCH, account="all", query="in:drafts X")], False),
    ("epistole, in brackets", [call(SEARCH, account="all", query="(in:drafts)")], True),
    ("another account", [call(SEARCH, account="home", query="in:drafts nadia")], False),
    ("a query for that person", [call(WORK, query="to:nadia@example.edu")], True),
    ("the other mailbox, that person", [call(HOME, query="to:nadia@example.edu")], False),
    ("a query for someone else", [call(WORK, query="to:ivo@example.edu")], False),
    ("a blank query", [call(WORK, query="  ")], True),
    ("threads", [call("mcp__claude_ai_Gmail__search_threads", query="in:drafts nadia")], False),
    ("a draft made for her", [call(CREATE, to=["nadia@example.edu"], subject="Hello")], True),
    ("a draft copied to her", [call(CREATE, to="ivo@example.edu", cc="nadia@x.example")], True),
    ("a draft in the other account", [call(CREATE, account="home", to="nadia@x.org")], False),
    ("a reply in that account", [call(CREATE, reply_to="work:r1", subject="Nadia")], True),
    ("a reply in the other", [call(CREATE, reply_to="home:r1", subject="Nadia")], False),
    ("a change in that account", [call(UPDATE, draft_id="work:r1", to="nadia@x.org")], True),
    ("a change in the other", [call(UPDATE, draft_id="home:r1", to="nadia@x.org")], False),
    ("a draft for someone else", [call(CREATE, to="ivo@example.edu", subject="Hello")], False),
    ("a draft opened", [call("mcp__claude_ai_Gmail__get_draft", draftId="r1")], False),
    ("a draft sent", [call("mcp__plugin_epistole_epistole__send_draft", to="nadia@x.org")], False),
    ("another tool", [call("Bash", command="list_drafts")], False),
    ("nothing", [], False),
]


@pytest.mark.parametrize(("calls", "passes"), [c[1:] for c in LISTED], ids=[c[0] for c in LISTED])
def test_what_counts_as_a_look(refused, calls, passes):
    done = []
    for made in calls:
        use = made["message"]["content"][0]
        # A search with a name in it found one draft. epistole's rows name no reader.
        row = {"thread": "work:1", "from": "Pat Lee", "subject": "Hello", "snippet": "Thanks."}
        rows = [row] if "query" in use["input"] else []
        done.append(result(json.dumps({"results": rows}), call_id=use["id"]))
    got = refused(ASK, tools(SEARCH, HOME, WORK), accounts(), user(), *calls, *done)
    assert (got is None) == passes, got


def test_a_greeting_and_a_result_name_the_draft_too(refused):
    body = "\n\nGood evening Nadia,\nIvo asked about the plan.\n\nPat"
    made = call(CREATE, reply_to="r1", body=body)
    assert refused(ASK, user(), made, result("saved")) is None
    about_ivo = "Send Quinn the reply to what Ivo asked."
    assert refused(about_ivo, user(), made, result("saved"))  # a body may name anyone
    for hello in ("Hello", "Hi", "Hey", "Good morning", "good afternoon", "Good evening"):
        made = call(CREATE, reply_to="r1", body=f"{hello}, Nadia,\n\nQuinn asked.")
        assert refused(ASK, user(), made, result("saved")) is None
        assert refused("Send Quinn the reply.", user(), made, result("saved"))
    made = call(CREATE, reply_to="r1", body="Good day, Nadia,\n")
    assert refused(ASK, user(), made, result("saved")) is None
    shown = result("To: Nadia Roe")
    opened = call(HOME.replace("list_drafts", "get_draft"), draftId="r1")
    assert refused(ASK, user(), opened, shown) is None
    assert refused(ASK, user(), call(HOME, query="newer_than:2d"), shown) is None
    recent = call(SEARCH, account="all", query="in:drafts newer_than:2d")
    assert refused(ASK, user(), recent, shown) is None
    # Names beyond ASCII are names too.
    zoe = "Send Zo\u00eb the reply."
    assert refused(zoe, user(), recent, result("To: Zo\u00eb Roe")) is None


def test_a_long_first_line_is_read_only_at_its_start(refused, sd):
    # The name sits right at the cut, and one letter more would make it another.
    line = "x" * (sd.GREETING_MAX - 6) + " Nadia"
    assert refused(ASK, user(), call(CREATE, body=line + "x")) is None
    assert refused(ASK, user(), call(CREATE, body="x" + line))


def test_several_single_looks_add_up(refused):
    first = call(CREATE, to="nadia@example.edu", subject="Hello")
    second = call(CREATE, to="ivo@example.edu", subject="Hello", call_id="toolu_2")
    both = "Send Nadia the reply. Send Ivo the reply."
    assert refused(both, user(), first, second) is None
    assert refused(both, user(), second)


def test_a_new_look_starts_empty(sd):
    looks = sd.Looks([], b"")
    assert looks.everywhere is False and looks.epistole == ""
    assert not (looks.connectors or looks.listed or looks.aliases or looks.looks or looks.known)
    fresh = sd.Call("x", {}, "1")
    assert (fresh.shown, fresh.failed) == ([], False)


@pytest.mark.parametrize(
    "message",
    [
        "It's an unsent reply, with Ivo copied.",
        "This is ready for you to send, email and all.",
        "The email to Nadia at Work is ready to send.",
        "The draft with the Zoom link and the PDF is ready to send.",
        "Reminder: send the reply.",
        "It's in your School Drafts, so send the reply.",
        "The email to Nad is unsent.",
        "Your reply is ready to send.",
        "Send the reply from your Work Gmail.",
        "The reply is a draft in your Work Drafts.",
        "Send the Budget draft to Nadia.",
        "Send the Budget draft.",
        "Send Mrs. Nadia the reply.",
        "Send Nadia the reply to Ivo's question.",
        "Send the reply to Dr. Ivo's question.",
        "Send Nadia Roe the reply.",
        "Send Dr. Ann Nadia the reply.",
        "Nadia Roe's reply is unsent.",
        "Your Work reply is unsent.",
        "Your School Gmail draft is unsent.",
        "Final draft is ready to send.",
        "Revised draft is in your Gmail, ready to send.",
        "Result: the reply is saved as a draft.",
        "Task: send the reply.",
        "The HTML email is ready to send.",
        "Open the file, then send the reply.",
        "Created a draft reply, ready for you to send.",
        "Saved as a draft in your Gmail.",
        "Done: the reply is ready to send.",
        "Remember to send the email.",
        "Hit send on the draft when you like.",
        "Don't forget to send the email.",
        "Reload Gmail first, then send the reply.",
        "The reply is a draft in Pat's Work Gmail.",
    ],
)
def test_one_draft_covers_a_sentence_that_names_nobody_or_its_reader(refused, message):
    made = call(CREATE, to="nadia@example.edu", subject="Budget plan")
    assert refused(message, accounts(), user(), made, result("saved")) is None
    assert refused(message, accounts(), user())


@pytest.mark.parametrize(
    "message",
    [
        "Send Ivo the reply.",
        "Item two is an unsent email to Ivo.",
        "Send the Monday email to Ed Ax Ivo.",
        "Ivo's email is unsent.",
        "- **Ivo**: the reply is unsent.",
        "Ivo is waiting for your reply, so send it.",
        "Your Ivo email is unsent.",
        # Every reader needs a look, not one of them.
        "Send the replies to Nadia and Ivo.",
        "Send the replies to Nadia, Ivo.",
        "Send the replies to Nadia, and Dr. Ivo.",
        "Send the replies to Nadia & Ivo.",
        "Send the replies to Nadia and to Ivo.",
        "Two unsent drafts, one for Nadia and one for Ivo.",
        "Unsent emails: for Nadia, for Ivo.",
        "The email is for Ivo, still unsent.",
        "Two emails are unsent: this one to Ivo, and it was late.",
        "I wrote the note to Ivo, and the email is unsent.",
        "The message to Ivo is an unsent email.",
        "The answer to Ivo is an unsent email.",
        "Two left: send Nadia the reply and send Ivo the draft.",
        "Nadia's reply and Ivo's reply are both unsent.",
        "Ivo needs your reply, so send it.",
        "Ivo still needs your reply, so send it.",
        "Ivo is still waiting for your reply, so send it.",
        "Ivo wants your reply, so send it.",
        "Ivo asked for your reply, so send it.",
        "Prof. Ivo: send the reply.",
        "Send Dr. Li the reply.",
        "Send the replies to Nadia Roe and Ivo Fox.",
        "The drafts for Dr. Nadia Roe and Dr. Ivo Fox are ready to send.",
        "Resend Ivo the email.",
        "Send Mr Ivo the reply.",
        "Send Mrs Ivo the reply.",
        "Send Ms Ivo the reply.",
        "Send Professor Ivo the reply.",
        "The email for Ivo is unsent.",
        "The Ivo reply is unsent.",
        "The Ivo e-mail is unsent.",
        "The Ivo draft is unsent.",
        "The Ivo follow-up is unsent.",
        "Ivo's follow-up is unsent.",
        "Ivo's draft is unsent.",
        # What the tool prints around a draft says nothing about whose it is.
        "Send Ivo the email with the attachments and the signature page.",
    ],
)
def test_one_draft_does_not_cover_a_sentence_about_another(refused, message):
    made = call(CREATE, to="nadia@example.edu", subject="A plan for Monday")
    done = result("Signature: none appended. Attachments: none. Restate exactly these to send.")
    assert refused(message, user(), made, done)


def test_a_company_is_known_by_its_address(refused):
    made = call(CREATE, to="sales@acme.example", subject="Quote for the sink")
    assert refused("The email to Acme is ready to send.", user(), made) is None
    assert refused("The email to Zenith is ready to send.", user(), made)


def test_a_label_is_no_reader_when_the_sentence_names_one(refused):
    made = call(CREATE, to="nadia@example.edu", subject="Hello")
    assert refused("**School:** the reply to Nadia is ready to send.", user(), made) is None
    assert refused("Nadia: the email is ready to send.", user(), made) is None
    assert refused("Ivo: the email is ready to send.", user(), made)
    for label in ("Next Steps", "Action Items", "Heads Up", "Your Turn", "Blocked", "Bottom Line"):
        assert refused(f"**{label}:** send the reply.", user(), made) is None


def test_a_search_for_one_person_covers_no_draft_for_another(refused):
    """The miss of issue 660: one person was looked up, another one's draft was named."""
    row = json.dumps({"drafts": [{"subject": "Budget", "toRecipients": ["ivo@example.edu"]}]})
    look = [call(HOME, query="to:ivo"), result(row)]
    for message in (
        "Send the email about the budget to Nadia.",
        "The email you wrote to Nadia is still a draft.",
        "There's still an unsent draft addressed to Nadia.",
        "Your response to Nadia is still sitting in drafts.",
    ):
        assert refused(message, user(), *look)
    assert refused("Send the email about the budget to Ivo.", user(), *look) is None


@pytest.mark.parametrize("named", ["link to Google Drive", "invite to Google Calendar"])
def test_a_product_is_no_reader(refused, named):
    made = call(CREATE, to="nadia@example.edu", subject="Hello")
    message = f"Your Thank You email to Nadia, with the {named}, is ready to send."
    assert refused(message, user(), made) is None


def test_every_unsent_sentence_needs_a_look(refused):
    message = "Send Nadia the reply. Send Ivo the reply."
    made = call(CREATE, to="nadia@example.edu", subject="Hello")
    reason = refused(message, user(), made, result("saved"))
    assert '("Send Ivo the reply.")' in reason


def found(*rows: str, **extra) -> dict:
    """epistole's search result: each row's thread id, in the text of a wrapper."""
    shown = {"results": [{"thread": r, "subject": "Hello"} for r in rows], **extra}
    text = json.dumps(shown, ensure_ascii=False, indent=1)
    return result(json.dumps({"result": f"<untrusted>{text}</untrusted>"}))


def test_an_account_that_failed_was_not_searched(refused):
    look = call(SEARCH, account="all", query="in:drafts")
    assert refused(ASK, user(), look, found("home:1")) is None
    failed = found("home:1", errors=[{"account": "work", "error": "not signed in"}])
    # The same call would fail again, so the refusal names the connectors when there are some.
    reason = refused(ASK, tools(SEARCH, HOME, WORK), user(), look, failed)
    assert reason and f"Call {WORK} and {HOME} with" in reason
    reason = refused(ASK, tools(SEARCH, HOME, WORK), user(), look, result("no", is_error=True))
    assert reason and f"Call {WORK} and {HOME} with" in reason
    # It still showed what it showed.
    failed = {"errors": [{"account": "work", "error": "not signed in"}]}
    row = {"thread": "home:1", "subject": "Plan for Nadia"}
    named = result(json.dumps({"results": [row], **failed}))
    assert refused(ASK, user(), look, named) is None


def test_missing_draft_ids_do_not_make_a_listing_partial(refused):
    missing = [{"account": "work", "error": "Gmail API error 403"}]
    look = call(SEARCH, account="all", query="in:drafts")
    assert refused(ASK, user(), look, found("home:1", draft_ids_missing=missing)) is None


def test_another_tools_failure_keeps_epistole_in_the_reason(refused):
    failed = result("no", is_error=True)
    assert SEARCH in refused(ASK, tools(SEARCH), user(), call(HOME), failed)


@pytest.mark.parametrize(
    ("tool", "tool_input", "shown", "whole"),
    [
        (SEARCH, {}, found(*[f"work:{i}" for i in range(9)]), True),
        (SEARCH, {}, found(*[f"work:{i}" for i in range(10)]), False),
        (SEARCH, {}, found(*[f"{a}:{i}" for i in range(6) for a in ("home", "work")]), True),
        (SEARCH, {"max_results": 50}, found(*[f"work:{i}" for i in range(49)]), True),
        (SEARCH, {"max_results": 1}, found("work:1"), False),
        (SEARCH, {"max_results": 0}, found("work:1"), False),
        (SEARCH, {"max_results": 100}, found(*[f"work:{i}" for i in range(50)]), False),
        (SEARCH, {"max_results": 100}, found(*[f"work:{i}" for i in range(49)]), True),
        (SEARCH, {}, found(*[f"work:{i}:x" for i in range(10)]), False),
        (SEARCH, {"max_results": "50"}, found(*[f"work:{i}" for i in range(10)]), False),
        (SEARCH, {}, found("work:1", not_shown=9), False),
        (SEARCH, {"account": "work"}, found("work:1", next_page_token="x"), False),
        (SEARCH, {"account": "work", "page_token": "x"}, found(), False),
        (WORK, {}, result("{}"), True),
        (WORK, {}, result('{"drafts": [{"id": "1"}]}'), True),
        (WORK, {}, result('{"drafts": [{"id": "1"}], "nextPageToken": "x"}'), False),
        (WORK, {"pageToken": "x"}, result("{}"), False),
    ],
)
def test_one_page_of_several_is_not_the_whole_folder(refused, tool, tool_input, shown, whole):
    if tool == SEARCH:
        tool_input = {"account": "all", "query": "in:drafts", **tool_input}
    look = call(tool)
    look["message"]["content"][0]["input"] = tool_input
    got = refused(ASK, tools(HOME, WORK), accounts(), user(), look, shown)
    assert (got is None) == whole


def test_a_result_is_read_as_the_tool_wrote_it(refused):
    """A key counts, not a subject that looks like one, and a plain string is a result too."""
    whole = call(SEARCH, account="all", query="in:drafts")
    odd = {"results": [{"thread": "work:1", "subject": '{"errors": 1, "not_shown": 2}'}]}
    assert refused(ASK, user(), whole, result(json.dumps(odd))) is None
    page = result()
    page["message"]["content"][0]["content"] = '{"nextPageToken": "x"}'
    assert refused("Your reply to Ivo is unsent.", tools(HOME), user(), call(HOME), page)
    page["message"]["content"][0]["content"] = '{"nextPageToken": ""}'
    assert refused("Your reply to Ivo is unsent.", tools(HOME), user(), call(HOME), page) is None


def test_a_page_covers_the_drafts_it_shows(refused):
    page = '{"drafts": [{"toRecipients": ["Nadia Roe <n@x.org>"]}], "nextPageToken": "x"}'
    assert refused(ASK, tools(HOME, WORK), accounts(), user(), call(WORK), result(page)) is None
    assert refused(ASK, tools(HOME, WORK), accounts(), user(), call(HOME), result(page))


def test_a_call_that_failed_is_no_look(refused):
    look = call(SEARCH, account="all", query="in:drafts")
    assert refused(ASK, user(), look, result("no", is_error=True))
    assert refused(ASK, user(), look, result("ok", is_error=False)) is None
    assert refused(ASK, user(), look) is None  # the result is not written yet
    # Another call's error says nothing about this one, in a line of its own or in the same.
    other = result("no", call_id="toolu_2", is_error=True)
    assert refused(ASK, user(), look, other, result()) is None
    both = result()
    both["message"]["content"] = other["message"]["content"] + both["message"]["content"]
    assert refused(ASK, user(), look, both) is None


def test_a_result_that_cannot_be_read_is_passed_over(refused, sd, tmp_path):
    look = call(SEARCH, account="all", query="in:drafts")
    blocks = ["tool_result", {"type": "tool_result", "tool_use_id": "x"}]
    odd = {"type": "user", "x": {"tool_use_id": "toolu_1"}, "message": {"content": blocks}}
    empty = {"type": "tool_result", "tool_use_id": "toolu_1", "message": {"content": None}}
    assert refused(ASK, user(), look, result("no", is_error=True), odd, empty)
    path = tmp_path / "cut.jsonl"
    write(path, user(), look, result("no", is_error=True))
    cut = b'{"type":"user","x":"tool_result","tool_use_id":"toolu_1", CUT\n'
    other = b'["tool_result",{"tool_use_id":"toolu_1"}]\n"tool_result"\n'
    path.write_bytes(path.read_bytes() + cut + other)
    assert sd.verdict(ASK, str(path), NOW)


def test_an_old_look_does_not_count(refused, sd):
    fresh, old = sd.FRESH_SEC - 5, sd.FRESH_SEC + 5
    for ago, passes in ((fresh, True), (old, False)):
        look = call(SEARCH, ago, account="all", query="in:drafts")
        got = refused(ASK, user(), look, result(), said("Working.", 1))
        assert (got is None) == passes, ago


def test_a_look_exactly_at_the_limit_counts(refused, sd):
    look = call(SEARCH, account="all", query="in:drafts")
    look["timestamp"] = stamp(sd.FRESH_SEC)[:19]
    assert refused(ASK, user(), look, result()) is None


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


def test_the_connectors_come_from_the_calls_when_the_start_names_none(refused, sd, monkeypatch):
    # Both mailboxes in use, and only one listed whole.
    monkeypatch.setattr(sd, "HEAD", 10)
    narrow = call(WORK, query="to:ivo", call_id="toolu_2")
    assert refused("Send Nadia the reply.", user(), call(HOME), result(), narrow)
    assert refused("Send Nadia the reply.", user(), call(HOME), result()) is None


def test_a_connector_known_only_by_its_account_must_be_listed_too(refused):
    listed = [user(), call(HOME), result()]
    reason = refused("Send Nadia the reply.", accounts(), *listed)
    assert reason and f"Call {WORK} with" in reason
    drive = accounts("## claude.ai Drive\nAccount address: pat@work.example.edu\nTools.")
    assert refused("Send Nadia the reply.", drive, *listed) is None


def test_two_mailboxes_of_one_domain_are_two(refused):
    lab = "\n\n## claude.ai Gmail lab\nAccount address: lab@work.example.edu\nTools."
    where = [accounts(ACCOUNTS + lab), user(), call(HOME), call(WORK, call_id="toolu_2")]
    reason = refused("Send Nadia the reply.", *where)
    assert reason and "Call mcp__claude_ai_Gmail_lab__list_drafts with" in reason


@pytest.mark.parametrize(
    ("look", "place", "passes"),
    [
        (call(WORK, query="to:nadia"), "your personal Gmail drafts", False),
        (call(WORK, query="to:nadia"), "your Work Gmail drafts", True),
        (call(HOME, query="to:nadia"), "your personal Gmail drafts", True),
        (call(HOME, query="to:nadia"), "your Work Gmail drafts", False),
        (call(SEARCH, account="home", query="in:drafts nadia"), "your personal Gmail", False),
        # A name no account is known by may be anyone's word for the mailbox looked at.
        (call(SEARCH, account="home", query="in:drafts nadia"), "her School inbox", True),
        (call(SEARCH, account="home", query="in:drafts nadia"), "the Home drafts", True),
        (call(CREATE, account="home", to="nadia@x.org"), "your School Gmail", True),
        (call(SEARCH, account="all", query="in:drafts nadia"), "your School Gmail", True),
    ],
)
def test_a_look_in_one_mailbox_says_nothing_about_another(refused, look, place, passes):
    message = f"The email to Nadia is still a draft in {place}."
    shown = result("To: Nadia Roe")
    assert (refused(message, accounts(), user(), look, shown) is None) == passes


def test_a_search_that_found_nothing_covers_nothing_even_when_it_failed(refused):
    """An account's error or a page token is not a draft."""
    failed = {"results": [], "errors": [{"account": "nadia", "error": "Nadia: sign-in expired"}]}
    look = call(SEARCH, account="all", query="in:drafts to:nadia")
    token = result('{"nextPageToken": "nadia1"}')
    for where in ([look, result(json.dumps(failed))], [call(HOME, query="to:nadia"), token]):
        assert refused("Send Nadia the reply.", user(), *where)
        assert refused("The email is drafted but not sent.", user(), *where)


@pytest.mark.parametrize(
    ("query", "nadia", "anyone"),
    [
        ("in:drafts to:nadia", True, True),
        ("in:drafts nadia budget-plan", True, True),
        # Some of these hits may be sent mail.
        ("(in:drafts OR in:sent) to:nadia", False, False),
        ("in:sent OR in:drafts nadia", False, False),
        ("in:drafts OR from:nadia", False, False),
        ("from:nadia OR (in:drafts)", False, False),
        ("from:nadia OR is:draft", False, False),
        ("from:nadia OR label:drafts", False, False),
        ("{in:drafts from:nadia}", False, False),
        ("{is:draft from:nadia}", False, False),
        ("{from:nadia label:drafts}", False, False),
        ("in:drafts in:inbox nadia", False, False),
        # A hit need not be hers.
        ("in:drafts (to:nadia OR to:ivo)", False, True),
        ("in:drafts {to:nadia to:ivo}", False, True),
        ("in:drafts to:(nadia|ivo)", False, True),
        ("in:drafts -to:nadia", False, True),
        ("in:drafts -in:sent", False, True),
        ("-to:nadia in:drafts", False, True),
        ("in:drafts (-nadia)", False, True),
    ],
)
def test_what_a_hit_says_depends_on_the_query(refused, query, nadia, anyone):
    row = {"thread": "work:1", "from": "Pat Lee", "subject": "Hello", "snippet": "Thanks."}
    look = [call(SEARCH, account="all", query=query), result(json.dumps({"results": [row]}))]
    assert (refused("Send Nadia the reply.", user(), *look) is None) == nadia
    assert (refused("Your reply is unsent.", user(), *look) is None) == anyone


@pytest.mark.parametrize("empty", ["{}", '{"drafts": []}', '{"results": []}'])
@pytest.mark.parametrize(
    "look", [call(HOME, query="to:nadia"), call(SEARCH, account="home", query="in:drafts nadia")]
)
def test_a_search_that_found_nothing_covers_nothing(refused, look, empty):
    where = [tools(HOME, WORK), accounts(), user(), look, result(empty)]
    assert refused("Your reply to Nadia is ready to send.", *where)
    assert refused("Your reply is ready to send.", *where)
    # A whole mailbox without drafts is a look at that mailbox.
    listed = [tools(WORK), accounts(), user(), call(WORK), result(empty)]
    assert refused("Your reply to Nadia is unsent in your Work Gmail.", *listed) is None


def test_a_later_look_does_not_undo_an_earlier_one(refused):
    start = [tools(SEARCH, HOME, WORK), accounts(), user()]
    ok = "Draft x:r1 created in {} (p@{}). To: x"
    made = [
        call(CREATE, account="school", to="ivo@x.org"),
        result(ok.format("school", "work.example.edu")),
        call(CREATE, account="home", to="ivo@x.org", call_id="toolu_2"),
        result(ok.format("home", "gmail.com"), call_id="toolu_2"),
    ]
    looks = [
        call(SEARCH, account=a, query="in:drafts", call_id=a) for a in ("all", "school", "home")
    ]
    message = "Send Nadia the reply."
    assert refused(message, *start, *looks[:2]) is None
    assert refused(message, *start, looks[1], looks[0]) is None
    assert refused(message, *start, *made, *looks[1:]) is None
    assert refused(message, *start, *made, looks[1])
    assert refused(message, *start, *made, looks[2])


def test_an_id_without_an_account_may_be_in_any_mailbox(refused):
    made = call(CREATE, reply_to="r1", to="nadia@x.org")
    assert refused(ASK, tools(HOME, WORK), accounts(), user(), made) is None


@pytest.mark.parametrize(
    "both",
    [
        "One draft in your Work Gmail and one in your personal Gmail are still unsent.",
        "Two drafts are still unsent in your Work and personal Gmail.",
        "Two emails are unsent in your personal and Work accounts.",
        "Two emails are unsent in your personal/Work inboxes.",
        "The email is unsent in your Work or in your personal Gmail.",
        "Two emails are unsent in your Work & personal Gmail.",
        "Two emails are unsent in your Work, and personal Gmail.",
        "One email is unsent in your Work account and two are your personal ones.",
        "Two emails are unsent in your personal, Work mailboxes.",
        "One email is unsent in your Work account and one in your personal one.",
    ],
)
def test_a_sentence_about_two_mailboxes_needs_a_look_at_both(refused, both):
    start = [tools(HOME, WORK), accounts(), user()]
    home, work = call(HOME, call_id="toolu_2"), call(WORK)
    for look in (home, work, call(SEARCH, account="home", query="in:drafts")):
        assert refused(both, *start, look)
    made = call(CREATE, account="work", to="nadia@x.org", call_id="toolu_3")
    assert refused(both, *start, made)
    assert refused(both, accounts(), user(), home, work) is None
    assert refused("The draft in your Work Gmail is still unsent.", *start, made) is None


@pytest.mark.parametrize(
    ("message", "look"),
    [
        ("The email to Nadia about the personal plan is unsent in your Work Gmail.", WORK),
        ("The draft to Nadia is in your Work Gmail, without the personal details.", WORK),
        ("The email to Nadia about the work trip is unsent in your personal Gmail.", HOME),
        ("It's in your personal Gmail drafts, so review it and send it before work.", HOME),
        ("The email for the work and the trip is unsent in your personal Gmail.", HOME),
    ],
)
def test_a_mailbox_word_used_otherwise_names_no_mailbox(refused, message, look):
    start = [tools(HOME, WORK), accounts(), user()]
    assert refused(message, *start, call(look)) is None
    assert refused(message, *start, call(WORK if look == HOME else HOME))
    made = call(CREATE, account="x", to="nadia@x.org")
    shown = f"Draft x:r1 created in x (p@{'work.example.edu' if look == WORK else 'gmail.com'})."
    assert refused(message, *start, made, result(shown)) is None


def test_an_epistole_account_is_known_by_its_own_calls(refused):
    home = call(CREATE, account="home", to="nadia@x.org")
    work = call(CREATE, account="work", to="ivo@x.org", call_id="toolu_2")
    assert refused("The email to Nadia in your Work Gmail is unsent.", user(), home, work)
    assert refused("The email to Nadia in your Home Gmail is unsent.", user(), home, work) is None


@pytest.mark.parametrize("key", ["body", "html", "plaintextBody", "htmlBody", "snippet"])
def test_a_body_names_its_reader_only_in_the_greeting(refused, key):
    text = '<div style="color:red;"><p>Ivo,</p><p>Nadia asked about the plan.</p></div>'
    opened = call(HOME.replace("list_drafts", "get_draft"), draftId="r1")
    where = [user(), opened, result(json.dumps({"message": {key: text}}))]
    assert refused("Send Ivo the reply.", *where) is None
    assert refused("Send Nadia the reply.", *where)


def test_an_epistole_account_is_known_by_the_address_it_drafts_from(refused):
    """Whatever its alias, the mailbox is the one the result names."""
    made = call(CREATE, account="School", to="nadia@x.org")
    where = [accounts(), user(), made]
    ok = result("Draft School:r1 created in School (p@work.example.edu). To: x")
    work = "The reply to Nadia is a draft in your Work Gmail."
    assert refused(work, *where, result("Draft school:r1 created in school. To: x"))
    assert refused(work, *where, ok) is None
    assert refused(work, *where, result("Draft school:r1 created in school (p@gmail.com). To: x"))


def test_a_whole_listing_covers_the_drafts_it_shows(refused):
    mine = call(SEARCH, account="work", query="in:drafts")
    where = [tools(HOME, WORK), accounts(), user()]
    assert refused("Send Nadia the reply.", *where, mine, result("To: Nadia Roe")) is None
    assert refused("Send Ivo the reply.", *where, mine, result("To: Nadia Roe"))
    # A list is not the one draft a sentence without a name is about.
    assert refused("Your reply is unsent.", *where, mine, result("To: Nadia Roe"))
    shown = result("To: Nadia Roe")
    assert refused("Send Nadia the reply.", *where, call(WORK), shown) is None
    assert refused("Send Nadia the reply.", *where, call(WORK), result())


def test_a_connector_of_an_unknown_account_covers_no_named_mailbox(refused):
    where = [user(), call(SEARCH, account="work", query="in:drafts ivo", call_id="toolu_2")]
    message = "The email to Nadia in your Work Gmail is unsent."
    assert refused(message, tools(HOME, WORK), *where, call(HOME), result())


def test_a_reply_from_a_mailbox_needs_a_look_there(refused):
    message = "Send Nadia the reply from your Work email."
    shown = result("To: Nadia Roe")
    assert refused(message, accounts(), user(), call(HOME, query="to:nadia"), shown)
    assert refused(message, accounts(), user(), call(WORK, query="to:nadia"), shown) is None


def test_an_epistole_account_stands_for_the_connector_of_its_domain(refused):
    mine = call(SEARCH, account="work", query="in:drafts")
    message = "Send Nadia the reply."
    where = [tools(HOME, WORK), accounts(), user()]
    assert refused(message, *where, mine, found("work:1"))
    home = call(HOME, call_id="toolu_2")
    assert refused(message, *where, mine, found("work:1"), home) is None


@pytest.mark.parametrize(
    ("domain", "place", "passes"),
    [
        ("work.example.edu", "your Work Gmail", True),
        ("work.example.edu", "your example gmail", True),
        ("work.example.edu", "your Work drafts", True),
        ("work.example.edu", "the Work inbox", True),
        ("work.example.edu", "his Work mailbox", True),
        ("work.example.edu", "the Work account", True),
        ("work.example.edu", "Work mail", True),
        ("work.example.edu", "your Work email", True),
        ("work.example.edu", "that Work email", False),
        ("work.example.edu", "the Work folder", False),
        ("work.example.edu", "your edu Gmail", False),
        ("ab.example.org", "your ab Gmail", True),
        ("gmail.com", "your personal Gmail", True),
        ("gmail.com", "your Gmail", False),
    ],
)
def test_a_mailbox_is_named_by_its_domain(refused, domain, place, passes):
    where = "## claude.ai Gmail 1a2b3c4d\nAccount address: pat@" + domain + "\nTools."
    message = f"The email to Nadia in {place} is unsent."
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
    ("odd blocks", user(["x", {"type": "text", "text": "I sent it"}])),
    ("an image", user([{"type": "image", "source": {}}])),
    (
        "after a reminder",
        user([{"text": "<system-reminder>x</system-reminder>"}, {"text": "I sent it"}]),
    ),
    ("after an indented reminder", user([{"text": "\n<system-reminder>x"}, {"text": "sent"}])),
    ("queued", {"type": "attachment", "attachment": {**QUEUED, "origin": {"kind": "human"}}}),
    ("queued, no origin", {"type": "attachment", "attachment": QUEUED}),
    ("queued, blocks", {"type": "attachment", "attachment": {**QUEUED, "prompt": [{"text": "x"}]}}),
]
WRITTEN = [
    ("a tool result", result("x", call_id="toolu_9")),
    ("a compaction summary", user("This session is being continued", isCompactSummary=True)),
    ("hook feedback", user("Stop hook feedback:\nx", isMeta=True)),
    ("hook feedback, unmarked", user("Stop hook feedback:\nx")),
    ("a prompt Claude Code wrote", user("x", isMeta=True)),
    ("an origin without a kind", user("x", origin={})),
    ("an indented reminder", user([{"type": "text", "text": "\n<system-reminder>x"}])),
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


def test_many_calls_with_large_results_stay_fast(refused):
    calls = [call(WORK, call_id=f"toolu_{i}", query="to:ivo") for i in range(300)]
    large = [result("x" * 50_000, call_id=f"toolu_{i}") for i in range(300)]
    began = time.process_time()
    assert refused(ASK, user(), *calls, *large)
    assert time.process_time() - began < 5  # about 0.3 s; the hook has 10 s


def test_a_line_cut_by_a_crash_is_skipped(sd, tmp_path):
    path = tmp_path / "t.jsonl"
    write(path, user(), *LOOK)
    path.write_bytes(path.read_bytes() + b'{"type":"user","message":{"content":"I se')
    assert sd.verdict(ASK, str(path), NOW) is None


@pytest.mark.parametrize("text", ["", "\n\n", "not json\n", '{"type":"summary"}\n', '"user"\n'])
def test_a_transcript_without_messages_cannot_be_read(sd, tmp_path, text):
    path = tmp_path / "t.jsonl"
    path.write_text(text)
    with pytest.raises(ValueError, match=r"^the transcript holds no messages$"):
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
    assert f"Call {WORK} and {HOME} with pageSize 50 and no query now" in decision["reason"]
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
    assert_log_line(
        row,
        level="WARN",
        target="phylax.sent_drafts",
        event="unchecked",
        message=f"{OPTION} could not check a final message; allowed",
        guard=OPTION,
        reason=row["reason"],
        session_id=SESSION,
    )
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
