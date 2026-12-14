import base64
import json
import stat

import httplib2
import pytest
from epistole import audit, gmail
from epistole_fake import FakeService, http_error
from googleapiclient.errors import HttpError


def make(**kw):
    svc = FakeService()
    svc.messages["m1"] = {
        "id": "m1",
        "threadId": "t1",
        "snippet": "hi",
        "payload": {"headers": [{"name": "Subject", "value": "Plan"}]},
    }
    svc.search_hits = ["m1"]
    return svc, gmail.Mailbox("school", "user@example.edu", svc, sleep=lambda s: None, **kw)


def test_search_returns_metadata():
    _, box = make()
    hits, nxt = box.search("from:x", 10, None)
    assert hits[0]["id"] == "m1" and hits[0]["threadId"] == "t1"
    assert nxt is None


def test_create_and_send_draft():
    svc, box = make()
    d = box.create_draft("cmF3", "t1")
    assert svc.drafts[d["id"]]["message"] == {"raw": "cmF3", "threadId": "t1"}
    box.send_draft(d["id"], "cmF3", "t1")
    assert svc.sent == [d["id"]] and svc.delivered == ["cmF3"]


class Flaky:
    def __init__(self, n, error):
        self.n = n
        self.error = error
        self.calls = 0

    def execute(self):
        self.calls += 1
        if self.n:
            self.n -= 1
            raise self.error
        return {"ok": True}


def timed(**kw):
    slept = []
    box = gmail.Mailbox("school", "user@example.edu", FakeService(), sleep=slept.append, **kw)
    return box, slept


def test_sender_is_default_send_as_and_cached():
    svc, box = make()
    svc.send_as = [
        {"sendAsEmail": "user@g.example.edu", "isPrimary": True},
        {"sendAsEmail": "user@example.edu", "isDefault": True},
    ]
    assert box.sender() == "user@example.edu"
    assert box.sender() == "user@example.edu"
    assert svc.send_as_calls == 1


def test_sender_falls_back_to_login_address():
    _, box = make()
    assert box.sender() == "user@example.edu"


def test_backoff_retries_429():
    _, box = make()
    assert box._run(Flaky(2, http_error(429))) == {"ok": True}


@pytest.mark.parametrize("reason", ["rateLimitExceeded", "userRateLimitExceeded"])
def test_retries_403_rate_limit(reason):
    _, box = make()
    req = Flaky(1, http_error(403, reason))
    assert box._run(req) == {"ok": True} and req.calls == 2


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"[1]",
        b'{"error": 5}',
        b'{"error": {"errors": [{"reason": "forbidden"}]}}',
    ],
)
def test_403_other_or_unparseable_is_not_retried(content):
    _, box = make()
    resp = type("R", (dict,), {"status": 403, "reason": "x"})()
    req = Flaky(1, HttpError(resp, content))
    with pytest.raises(HttpError):
        box._run(req)
    assert req.calls == 1


def test_non_retryable_status_raises_immediately():
    _, box = make()
    req = Flaky(1, http_error(404))
    with pytest.raises(HttpError):
        box._run(req)
    assert req.calls == 1


def test_gives_up_after_tries():
    _, box = make()
    req = Flaky(10, http_error(503))
    with pytest.raises(HttpError):
        box._run(req)
    assert req.calls == 4


def test_full_jitter_sleeps_within_exponential_window():
    seen = []

    def rand(lo, hi):
        seen.append((lo, hi))
        return hi / 2

    box, slept = timed(rand=rand)
    box._run(Flaky(3, http_error(429)))
    assert seen == [(0, 1), (0, 2), (0, 4)]
    assert slept == [0.5, 1.0, 2.0]


def test_retry_after_header_honoured_and_capped():
    box, slept = timed(rand=lambda lo, hi: 0)
    box._run(Flaky(1, http_error(429, headers={"retry-after": "7"})))
    box._run(Flaky(1, http_error(429, headers={"retry-after": "999"})))
    assert slept == [7.0, 32.0]


@pytest.mark.parametrize("hint", ["nan", "inf", "-5"])
def test_unusable_retry_after_falls_back_to_jitter(hint):
    box, slept = timed(rand=lambda lo, hi: hi)
    box._run(Flaky(1, http_error(429, headers={"retry-after": hint})))
    assert slept == [1]


def test_non_numeric_retry_after_falls_back_to_jitter():
    box, slept = timed(rand=lambda lo, hi: hi)
    box._run(Flaky(1, http_error(429, headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"})))
    assert slept == [1]


def test_audit_is_metadata_only_and_private(tmp_path):
    audit.record(
        tmp_path,
        "send",
        account="school",
        id="school:d1",
        to=["b@x"],
        subject="Plan",
        body="SECRET",
    )
    line = (tmp_path / "audit.jsonl").read_text().strip()
    data = json.loads(line)
    assert "body" not in data and data["subject"] == "Plan"
    assert stat.S_IMODE((tmp_path / "audit.jsonl").stat().st_mode) == 0o600


def test_audit_strips_crlf_from_fields(tmp_path):
    audit.record(tmp_path, "draft", subject='a\r\n{"event": "send"}\nb', to=["x\ny@example.com"])
    text = (tmp_path / "audit.jsonl").read_text()
    assert len(text.splitlines()) == 1
    data = json.loads(text)
    assert "\n" not in data["subject"] and "\r" not in data["subject"]
    assert "\n" not in data["to"][0]


def test_audit_never_raises_on_os_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    audit.record(blocker / "sub", "send", account="school")
    audit.record(tmp_path / "ro-missing" / "x", "send")


def test_audit_drops_entry_when_write_fails(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(audit.os, "open", boom)
    audit.record(tmp_path, "send", account="school")
    assert not (tmp_path / "audit.jsonl").exists()


# --- sender fallback and draft retries ---


def test_sender_falls_back_and_caches_when_send_as_list_fails():
    svc, box = make()
    svc.fail["settings.sendAs.list"] = [http_error(403, "insufficientPermissions")]
    svc.send_as = [{"sendAsEmail": "other@example.edu", "isDefault": True}]
    assert box.sender() == "user@example.edu"
    assert box.sender() == "user@example.edu"
    assert svc.calls.count("settings.sendAs.list") == 1


def test_sender_falls_back_after_persistent_503():
    svc, box = make()
    svc.fail["settings.sendAs.list"] = [http_error(503)] * 4
    assert box.sender() == "user@example.edu"


def test_sender_falls_back_on_missing_email_or_bad_payload():
    svc, box = make()
    svc.send_as = [{"isDefault": True}]
    assert box.sender() == "user@example.edu"
    svc2, box2 = make()
    svc2.send_as = None
    assert box2.sender() == "user@example.edu"


def test_send_draft_not_retried_on_5xx_and_reports_unknown_outcome():
    svc, box = make()
    _stored_draft(svc)
    svc.fail["drafts.send"] = [http_error(500), http_error(500)]
    with pytest.raises(gmail.SendOutcomeUnknown, match="check Sent before retrying"):
        box.send_draft("d1", "cmF3", "t1")
    assert svc.calls == ["drafts.send"] and svc.sent == []


def test_send_draft_network_error_reports_unknown_outcome():
    svc, box = make()
    _stored_draft(svc)
    svc.fail["drafts.send"] = [TimeoutError()]
    with pytest.raises(gmail.SendOutcomeUnknown):
        box.send_draft("d1", "cmF3", "t1")
    assert svc.calls == ["drafts.send"]


@pytest.mark.parametrize(
    "err",
    [
        http_error(429),
        http_error(403, "userRateLimitExceeded"),
    ],
)
def test_send_draft_retried_when_rejected_before_work(err):
    svc, box = make()
    _stored_draft(svc)
    svc.fail["drafts.send"] = [err]
    box.send_draft("d1", "cmF3", "t1")
    assert svc.calls == ["drafts.send", "drafts.send"] and svc.sent == ["d1"]


def test_create_draft_not_retried_on_5xx_but_retried_on_429():
    svc, box = make()
    svc.fail["drafts.create"] = [http_error(503)]
    with pytest.raises(gmail.DraftOutcomeUnknown):
        box.create_draft("cmF3", None)
    assert svc.calls == ["drafts.create"]
    svc.fail["drafts.create"] = [http_error(429)]
    box.create_draft("cmF3", None)
    assert svc.drafts and svc.calls.count("drafts.create") == 3


def test_504_retried_when_idempotent():
    _, box = make()
    req = Flaky(1, http_error(504))
    assert box._run(req) == {"ok": True} and req.calls == 2


@pytest.mark.parametrize(
    "err", [TimeoutError(), ConnectionResetError(), httplib2.ServerNotFoundError("dns")]
)
def test_network_errors_retried_when_idempotent(err):
    _, box = make()
    req = Flaky(1, err)
    assert box._run(req) == {"ok": True} and req.calls == 2


def test_network_error_gives_up_after_tries():
    _, box = make()
    req = Flaky(10, TimeoutError())
    with pytest.raises(TimeoutError):
        box._run(req)
    assert req.calls == 4


def test_network_and_5xx_not_retried_when_not_idempotent():
    _, box = make()
    for err in (TimeoutError(), http_error(500)):
        req = Flaky(1, err)
        with pytest.raises(type(err)):
            box._run(req, idempotent=False)
        assert req.calls == 1


def test_sleep_budget_raises_last_error_when_next_sleep_would_exceed():
    box, slept = timed(rand=lambda lo, hi: 0)
    req = Flaky(10, http_error(429, headers={"retry-after": "32"}))
    with pytest.raises(HttpError):
        box._run(req)
    assert slept == [32.0] and req.calls == 2


def test_sleep_budget_allows_exactly_sixty():
    box, slept = timed(rand=lambda lo, hi: 0)
    req = Flaky(10, http_error(429, headers={"retry-after": "30"}))
    with pytest.raises(HttpError):
        box._run(req, tries=5)
    assert slept == [30.0, 30.0] and req.calls == 3


def test_run_rejects_zero_tries():
    _, box = make()
    with pytest.raises(ValueError):
        box._run(Flaky(0, http_error(429)), tries=0)


def test_search_skips_message_deleted_between_list_and_get():
    svc, box = make()
    svc.search_hits = ["m1", "gone"]
    hits, _ = box.search("x", 10, None)
    assert [h["id"] for h in hits] == ["m1"]


def test_search_still_fails_on_other_errors():
    svc, box = make()
    svc.fail["messages.get"] = [http_error(400)]
    with pytest.raises(HttpError):
        box.search("x", 10, None)


def test_search_paginates():
    svc, box = make()
    for i in (2, 3):
        svc.messages[f"m{i}"] = {"id": f"m{i}", "threadId": "t1"}
    svc.search_hits = ["m1", "m2", "m3"]
    first, tok = box.search("x", 2, None)
    assert [h["id"] for h in first] == ["m1", "m2"] and tok
    second, tok = box.search("x", 2, tok)
    assert [h["id"] for h in second] == ["m3"] and tok is None


def test_attachment_without_data_is_empty():
    svc, box = make()
    svc.attachment_data = ""
    assert box.attachment("m1", "a") == b""


def test_fake_rejects_unknown_format():
    svc = FakeService()
    with pytest.raises(TypeError):
        svc.users().messages().get(userId="me", id="m1", format="metdata")
    with pytest.raises(TypeError):
        svc.users().threads().get(userId="me", id="t", format="raw")


def test_audit_refuses_symlinked_log(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    victim.chmod(0o644)
    base = tmp_path / "base"
    base.mkdir()
    (base / "audit.jsonl").symlink_to(victim)
    audit.record(base, "send", account="school")
    assert victim.read_text() == "keep"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644


def test_audit_tightens_existing_loose_file_before_writing(tmp_path):
    log = tmp_path / "audit.jsonl"
    log.write_text("")
    log.chmod(0o644)
    audit.record(tmp_path, "send", account="school")
    assert stat.S_IMODE(log.stat().st_mode) == 0o600 and log.read_text()


def test_audit_serialises_non_json_values(tmp_path):
    from pathlib import Path

    audit.record(tmp_path, "draft", attachments=[Path("/x/y.pdf")], to={"a@example.com"})
    data = json.loads((tmp_path / "audit.jsonl").read_text())
    assert data["attachments"] == ["/x/y.pdf"]


# --- shared sleep budget, audit fallbacks, draft outcomes ---


def test_search_shares_one_sleep_budget_across_hits():
    svc, box = make()
    slept = []
    box.sleep = slept.append
    svc.search_hits = [f"m{i}" for i in range(50)]
    for i in range(50):
        svc.messages[f"m{i}"] = {"id": f"m{i}", "threadId": "t"}
    svc.fail["messages.get"] = [
        e for _ in range(50) for e in (http_error(429, headers={"retry-after": "30"}), None)
    ]
    with pytest.raises(HttpError):
        box.search("x", 50, None)
    assert sum(slept) <= 60 and slept == [30.0, 30.0]


def test_separate_operations_get_fresh_budgets():
    svc, box = make()
    slept = []
    box.sleep = slept.append
    svc.fail["messages.get"] = [http_error(429, headers={"retry-after": "30"})] * 2
    box.message("m1")
    svc.fail["messages.get"] = [http_error(429, headers={"retry-after": "30"})] * 2
    box.message("m1")
    assert slept == [30.0] * 4


def test_audit_survives_missing_nofollow_and_cloexec(tmp_path, monkeypatch):
    monkeypatch.delattr(audit.os, "O_NOFOLLOW", raising=False)
    monkeypatch.delattr(audit.os, "O_CLOEXEC", raising=False)
    audit.record(tmp_path, "send", account="school")
    assert (tmp_path / "audit.jsonl").read_text()


def test_audit_survives_missing_fchmod(tmp_path, monkeypatch):
    monkeypatch.delattr(audit.os, "fchmod", raising=False)
    audit.record(tmp_path, "send", account="school")
    assert (tmp_path / "audit.jsonl").read_text()


@pytest.mark.parametrize("err", [http_error(503), TimeoutError()])
def test_create_draft_unknown_outcome_says_check_drafts(err):
    svc, box = make()
    svc.fail["drafts.create"] = [err]
    with pytest.raises(gmail.DraftOutcomeUnknown, match="check Drafts before retrying"):
        box.create_draft("cmF3", None)
    assert svc.calls == ["drafts.create"]


def test_create_draft_client_error_stays_plain():
    svc, box = make()
    svc.fail["drafts.create"] = [http_error(400)]
    with pytest.raises(HttpError):
        box.create_draft("cmF3", None)


def test_search_list_call_shares_the_sleep_budget():
    svc, box = make()
    slept = []
    box.sleep = slept.append
    svc.search_hits = [f"m{i}" for i in range(5)]
    for i in range(5):
        svc.messages[f"m{i}"] = {"id": f"m{i}", "threadId": "t"}
    throttle = http_error(429, headers={"retry-after": "30"})
    svc.fail["messages.list"] = [throttle, None]
    svc.fail["messages.get"] = [throttle, None, throttle, None]
    with pytest.raises(HttpError):
        box.search("x", 5, None)
    assert sum(slept) <= 60 and slept == [30.0, 30.0]


def test_fake_garbage_page_token_is_an_http_400():
    _, box = make()
    with pytest.raises(HttpError) as err:
        box.search("x", 5, "not-a-token")
    assert err.value.resp.status == 400


def _stored_draft(svc, raw="cmF3"):
    svc.drafts["d1"] = {"message": {"raw": raw, "threadId": "t1"}}


def test_send_draft_sends_the_supplied_raw_in_its_thread():
    svc, box = make()
    _stored_draft(svc, raw="b2xk")
    box.send_draft("d1", "bmV3", "t1")
    assert svc.delivered == ["bmV3"] and svc.sent == ["d1"]


@pytest.mark.parametrize(
    "err",
    [
        __import__("ssl").SSLError("bad record mac"),
        OSError(101, "Network is unreachable"),
        __import__("socket").gaierror(-2, "Name or service not known"),
        http_error(404),
    ],
)
def test_send_draft_transport_failures_and_404_are_unknown_outcomes(err):
    svc, box = make()
    _stored_draft(svc)
    svc.fail["drafts.send"] = [err]
    with pytest.raises(gmail.SendOutcomeUnknown, match="check Sent before retrying"):
        box.send_draft("d1", "cmF3", "t1")
    assert svc.calls == ["drafts.send"]


def test_send_draft_local_file_error_is_not_a_network_error():
    svc, box = make()
    _stored_draft(svc)
    svc.fail["drafts.send"] = [FileNotFoundError(2, "No such file")]
    with pytest.raises(FileNotFoundError):
        box.send_draft("d1", "cmF3", "t1")


def test_get_raw_draft_returns_raw_and_thread():
    svc, box = make()
    _stored_draft(svc)
    assert box.get_raw_draft("d1") == {"id": "m-d1", "raw": "cmF3", "threadId": "t1"}


def test_send_draft_uploads_a_large_message_as_media():
    svc, box = make()
    big = b"To: b@example.com\r\n\r\n" + b"x" * (gmail.UPLOAD_ABOVE + 1)
    raw = base64.urlsafe_b64encode(big).decode()
    _stored_draft(svc)
    box.send_draft("d1", raw, "t1")
    (media,) = svc.send_media
    assert media is not None and media.mimetype() == "message/rfc822" and media.resumable()
    assert media.getbytes(0, media.size()) == big
    assert svc.delivered == [raw]


def test_send_draft_keeps_a_small_message_in_the_json_body():
    svc, box = make()
    _stored_draft(svc)
    box.send_draft("d1", "cmF3", "t1")
    assert svc.send_media == [None]


# --- signature ---


def test_signature_comes_from_the_default_send_as_in_the_same_lookup():
    svc, box = make()
    svc.send_as = [
        {"sendAsEmail": "user@g.example.edu", "isPrimary": True, "signature": "<b>other</b>"},
        {"sendAsEmail": "user@example.edu", "isDefault": True, "signature": "<b>AJ</b>"},
    ]
    assert box.signature() == "<b>AJ</b>"
    assert box.sender() == "user@example.edu"
    assert svc.send_as_calls == 1


@pytest.mark.parametrize("value", [None, "", 7, ["<b>x</b>"]])
def test_signature_is_empty_when_unset_or_not_a_string(value):
    svc, box = make()
    entry = {"sendAsEmail": "user@example.edu", "isDefault": True}
    if value is not None:
        entry["signature"] = value
    svc.send_as = [entry]
    assert box.signature() == ""
    assert box.sender() == "user@example.edu"


def test_signature_is_empty_when_send_as_list_fails():
    svc, box = make()
    svc.fail["settings.sendAs.list"] = [http_error(403, "insufficientPermissions")]
    svc.send_as = [{"sendAsEmail": "other@example.edu", "isDefault": True, "signature": "<b>x</b>"}]
    assert box.signature() == ""
    assert box.sender() == "user@example.edu"
    assert svc.calls.count("settings.sendAs.list") == 1
