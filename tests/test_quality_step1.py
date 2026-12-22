"""quality/step1 runs and decides budget mode's Test 1, and prices jobs, as registered."""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import pathlib
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "quality" / "step1"))
import cost  # ty: ignore[import-not-found]
import digest as d  # ty: ignore[import-not-found]

STEP1 = d.HERE

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
# A moment inside the registered window, so the tests do not depend on its dates.
NOW = d.START + datetime.timedelta(hours=20)


def usage(**over):
    return {"input_tokens": 1000, "output_tokens": 100, **over}


# --- prices ---------------------------------------------------------------------------------


def test_every_token_type_has_its_own_price():
    u = usage(
        cache_read_input_tokens=10_000,
        cache_creation_input_tokens=3000,
        cache_creation={"ephemeral_1h_input_tokens": 1000, "ephemeral_5m_input_tokens": 2000},
    )
    want = (1000 * 4 + 2000 * 5 + 1000 * 8 + 10_000 * 0.20 + 100 * 20) / 1e6
    assert cost.usage_cost(OPUS, u) == pytest.approx(want)


@pytest.mark.parametrize(
    ("read", "rate"), [(99_000, (0.10, 0.01, 0.5)), (99_001, (0.5, 0.05, 2.5))]
)
def test_haiku_costs_more_once_the_prompt_with_its_cache_passes_100k(read, rate):
    u = usage(cache_read_input_tokens=read)
    want = (1000 * rate[0] + read * rate[1] + 100 * rate[2]) / 1e6
    assert cost.usage_cost(HAIKU, u) == pytest.approx(want)


def test_requests_in_one_record_are_priced_by_their_own_length():
    part = {"input_tokens": 60_000, "output_tokens": 10}
    whole = {"input_tokens": 120_000, "output_tokens": 20, "iterations": [part, part]}
    assert cost.usage_cost(HAIKU, whole) == pytest.approx((120_000 * 0.1 + 20 * 0.5) / 1e6)


def test_a_record_listing_only_its_last_request_is_priced_whole():
    last = {"input_tokens": 10, "output_tokens": 10}
    u = usage(iterations=[last])
    assert cost.usage_cost(OPUS, u) == cost.usage_cost(OPUS, usage())


def test_a_compaction_only_the_iterations_show_is_paid_for():
    compaction = {"type": "compaction", "input_tokens": 180_000, "output_tokens": 3500}
    message = {"type": "message", "input_tokens": 23_000, "output_tokens": 1000}
    u = {"input_tokens": 23_000, "output_tokens": 1000, "iterations": [compaction, message]}
    assert cost.usage_cost(OPUS, u) == pytest.approx((203_000 * 4 + 4500 * 20) / 1e6)
    counted = cost.all_tokens(u)
    assert (counted["input"], counted["output"]) == (203_000, 4500)


def test_iterations_that_disagree_with_the_totals_are_an_error():
    u = usage(iterations=[{"input_tokens": 5, "output_tokens": 500}])
    with pytest.raises(ValueError, match="neither cover nor fit"):
        cost.usage_cost(OPUS, u)


def test_fast_mode_us_inference_and_searches_add_up():
    base = cost.usage_cost(OPUS, usage())
    assert cost.usage_cost(OPUS, usage(speed="fast")) == pytest.approx(2 * base)
    assert cost.usage_cost(OPUS, usage(inference_geo="us")) == pytest.approx(1.1 * base)
    searched = usage(server_tool_use={"web_search_requests": 3})
    assert cost.usage_cost(OPUS, searched) == pytest.approx(base + 0.03)


def test_an_unknown_model_is_an_error_not_a_free_one():
    with pytest.raises(ValueError, match="no list price"):
        cost.usage_cost("claude-next", usage())


def line(key, model=OPUS, **over):
    message = {"id": key, "model": model, "usage": usage(**over)}
    return json.dumps({"type": "assistant", "message": message}) + "\n"


def test_a_job_counts_each_message_once_with_its_subagents(tmp_path):
    main, resumed = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    notice = json.dumps(
        {"type": "assistant", "message": {"id": "n", "model": "<synthetic>", "usage": usage()}}
    )
    main.write_text(line("m1", output_tokens=5) + line("m1") + notice + "\n" + '{"type":"user"}\n')
    resumed.write_text(line("m1") + line("m2"))
    sub = tmp_path / "a" / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(line("s1", model=HAIKU))
    got = cost.job([main, resumed])
    assert (got["messages"], got["output"], got["files"]) == (3, 300, 3)
    assert got["models"][OPUS]["messages"] == 2 and got["models"][HAIKU]["messages"] == 1
    assert got["usd"] == pytest.approx(
        2 * cost.usage_cost(OPUS, usage()) + cost.usage_cost(HAIKU, usage())
    )


def test_a_line_separator_inside_a_message_does_not_split_it(tmp_path):
    record = json.loads(line("m1"))
    record["message"]["content"] = "one\u2028two\u0085three"
    path = tmp_path / "a.jsonl"
    path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    assert cost.job([path])["messages"] == 1


def test_a_jobs_tokens_include_what_a_compaction_used(tmp_path):
    parts = [{"input_tokens": 9000, "output_tokens": 50}, usage()]
    path = tmp_path / "a.jsonl"
    path.write_text(line("m1", iterations=parts))
    got = cost.job([path])
    assert (got["input"], got["output"]) == (10_000, 150)
    assert got["models"][OPUS]["input"] == 10_000


def test_an_empty_or_broken_transcript_is_an_error(tmp_path, capsys):
    empty, broken = tmp_path / "e.jsonl", tmp_path / "b.jsonl"
    empty.write_text("")
    broken.write_text(line("m1") + "{")
    assert cost.main([str(empty)]) == 1 and "no priced message" in capsys.readouterr().err
    assert cost.main([str(broken)]) == 1 and "b.jsonl:2" in capsys.readouterr().err


# --- opening a job --------------------------------------------------------------------------


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "DATA", tmp_path / "step1")
    monkeypatch.setattr(d, "PUBLISHED", tmp_path / "published.json")
    monkeypatch.setattr(d, "uncommitted", lambda: "")
    monkeypatch.setattr(d, "DEVIATIONS", tmp_path / "DEVIATIONS.md")
    d.DEVIATIONS.write_text("# none yet\n")
    monkeypatch.setattr(d.trial, "claude_version", lambda: "2.1.352")
    return tmp_path


FACTS = [f"Fact number {n} is value-{n * 7}." for n in range(1, 60)]


def files(folder, chars=50_000, extra=""):
    source, request = folder / "s.txt", folder / "r.txt"
    text = extra + "\n".join(FACTS) + "\n"
    source.write_text(text + "x" * (chars - len(text)))
    request.write_text("Which values matter?")
    return source, request


def test_a_job_needs_20000_tokens_inside_the_trial_dates(data):
    with pytest.raises(SystemExit, match="about 20,000 tokens"):
        d.add(*files(data, 49_999), "trial", NOW)
    with pytest.raises(SystemExit, match="to 800,000"):
        d.add(*files(data, 2_000_001), "trial", NOW)
    for when in (d.START - datetime.timedelta(seconds=1), d.END):
        with pytest.raises(SystemExit, match="takes jobs from"):
            d.add(*files(data), "trial", when)
    assert d.add(*files(data), "trial", d.START) == "J01"


def test_an_empty_request_a_repeated_source_and_a_13th_job_are_refused(data):
    source, request = files(data)
    request.write_text(" \n")
    with pytest.raises(SystemExit, match="is empty"):
        d.add(source, request, "trial", NOW)
    d.add(*files(data), "trial", NOW)
    with pytest.raises(SystemExit, match="J01 is already this source and request"):
        d.add(*files(data), "trial", NOW)
    for n in range(2, 13):
        assert d.add(*files(data, extra=f"{n}\n"), "trial", NOW) == f"J{n:02d}"
    with pytest.raises(SystemExit, match="all 12 jobs are taken"):
        d.add(*files(data, extra="13\n"), "trial", NOW)


# --- a whole job, with the sessions faked -----------------------------------------------------


def question(n, risk="none", quote=None):
    return {
        "question": f"What is fact {n}?",
        "answer": f"value-{n * 7}",
        "quote": quote or FACTS[n - 1],
        "risk": risk,
    }


class Sessions:
    """Stands in for `claude -p`. Haiku's digest drops the facts in LOST."""

    def __init__(self, lost=(), key=None):
        self.lost, self.calls = set(lost), []
        self.keys = key or [[question(n) for n in range(1, 21)]]

    def __call__(self, kind, model, text, log, schema):
        self.calls.append((kind, model, text))
        out: dict = {"subtype": "success", "usage": usage(), "stop_reason": "end_turn"}
        if kind == "key":
            return {**out, "structured_output": {"questions": self.keys.pop(0)}}
        if kind == "digest":
            lost = self.lost if model == HAIKU else set()
            return {**out, "result": " ".join(f"v{n}" for n in range(1, 21) if n not in lost)}
        if kind == "answer":
            digest = text.split("<digest>")[1].split("</digest>")[0].split()
            answers = [
                {"number": n, "answer": "yes" if f"v{n}" in digest else "not in the digest"}
                for n in range(1, 21)
            ]
            return {**out, "structured_output": {"answers": answers}}
        given = [p.rsplit("Given: ", 1)[1].split("\n")[0] for p in text.split("Question: ")[1:]]
        marks = [{"number": n, "correct": g == "yes"} for n, g in enumerate(given, 1)]
        return {**out, "structured_output": {"marks": marks}}


def go(data, monkeypatch, fake):
    monkeypatch.setattr(d, "session", fake)
    name = d.add(*files(data), "trial", NOW)
    return d.run_job(name)


def test_a_job_scores_both_models_against_one_frozen_key(data, monkeypatch):
    fake = Sessions(lost={3, 4})
    got = go(data, monkeypatch, fake)
    assert got["models"]["haiku"]["correct"] == [18] * 3
    assert got["models"]["opus"]["correct"] == [20] * 3
    kinds = [k for k, _, _ in fake.calls]
    assert kinds[0] == "key"  # frozen before any digest
    assert sorted(kinds[1:]) == ["answer"] * 6 + ["digest"] * 6 + ["grade"] * 6
    assert sorted(m for k, m, _ in fake.calls if k == "digest") == [HAIKU] * 3 + [OPUS] * 3
    assert len({t for k, _, t in fake.calls if k == "digest"}) == 1  # one prompt for both


def test_no_session_sees_more_than_it_may(data, monkeypatch):
    fake = Sessions()
    go(data, monkeypatch, fake)
    for kind, _, text in fake.calls:
        assert ("value-7." in text) == (kind in ("key", "digest")), kind  # the source
        assert ("Expected: value-7" in text) == (kind == "grade"), kind  # the key
        if kind in ("answer", "grade"):
            assert "haiku" not in text.lower() and "opus" not in text.lower()
        if kind == "digest":
            assert "What is fact" not in text


def test_a_finished_job_runs_nothing_again_and_a_stopped_one_resumes(data, monkeypatch):
    fake = Sessions()
    first = go(data, monkeypatch, fake)
    count = len(fake.calls)
    assert d.run_job("J01") == first and len(fake.calls) == count
    (d.DATA / "J01" / "scores" / "opus-r2.json").unlink()
    d.run_job("J01")
    assert [k for k, _, _ in fake.calls[count:]] == ["answer", "grade"]


def test_a_question_whose_quote_is_not_in_the_source_is_replaced(data, monkeypatch):
    first = [question(n) for n in range(1, 21)]
    first[4] = question(5, quote="Fact number 5 is something else.")
    first[5] = question(6, quote="Fact")  # too short to show anything
    second = [question(1), question(21), question(22)]  # a repeat, then two good ones
    got = go(data, monkeypatch, Sessions(key=[first, second]))
    key = d.read(d.DATA / "J01" / "key.json")
    asked = [q["question"] for q in key["questions"]]
    assert len(set(asked)) == 20 and "What is fact 5?" not in asked and "What is fact 22?" in asked
    assert got["questions_replaced"] == 2


def test_a_quote_may_differ_in_whitespace_only():
    source = d.squash("disk  usage\n reached 91%  on Tuesday")
    assert d.quoted({"quote": "usage reached\t91%"}, source)
    assert not d.quoted({"quote": "usage reached 92%"}, source)


def test_a_key_that_never_fills_stops_before_any_digest(data, monkeypatch):
    fake = Sessions(key=[[question(1)] for _ in range(d.KEY_ROUNDS)])
    with pytest.raises(d.trial.HarnessError, match="1 of 20 questions"):
        go(data, monkeypatch, fake)
    assert {k for k, _, _ in fake.calls} == {"key"}


def test_a_digest_that_never_came_scores_zero_and_has_no_cost(data, monkeypatch):
    fake = Sessions()

    def out_of_time(kind, model, text, log, schema):
        if (kind, model) == ("digest", HAIKU):
            return {"is_error": True}  # what a timeout leaves
        return fake(kind, model, text, log, schema)

    got = go(data, monkeypatch, out_of_time)
    assert got["models"]["haiku"]["correct"] == [0] * 3
    assert got["models"]["haiku"]["failed"] == 3
    assert [k for k, _, _ in fake.calls].count("answer") == 3  # Opus's digests only
    assert d.cost_ratio(got) == math.inf


def test_a_mark_list_that_skips_a_question_is_asked_again_then_refused(data, monkeypatch):
    fake = Sessions()
    tries = []

    def short(kind, model, text, log, schema):
        reply = fake(kind, model, text, log, schema)
        if kind == "grade":
            tries.append(log.name)
            reply["structured_output"]["marks"].pop()
        return reply

    with pytest.raises(d.trial.HarnessError, match="marks numbered"):
        go(data, monkeypatch, short)
    assert [t for t in tries if "haiku-r1" in t] == [
        f"grade-haiku-r1-a{n}.jsonl" for n in (1, 2, 3)
    ]


def test_uncommitted_or_changed_scripts_and_a_changed_source_are_refused(data, monkeypatch):
    monkeypatch.setattr(d, "session", Sessions())
    d.add(*files(data), "trial", NOW)
    monkeypatch.setattr(d, "uncommitted", lambda: " M quality/step1/digest.py")
    with pytest.raises(SystemExit, match="commit the trial's files first"):
        d.run_job("J01")
    monkeypatch.setattr(d, "uncommitted", lambda: "")
    d.run_job("J01")
    first = d.inputs()
    with monkeypatch.context() as patch:
        patch.setattr(d, "inputs", lambda: "other")
        with pytest.raises(SystemExit, match=first):
            d.run_job("J01")
        d.DEVIATIONS.write_text(f"## 2026-12-28: `{first}` was replaced\n")
        assert d.run_job("J01")["inputs"] == sorted([first, "other"])
    d.DEVIATIONS.write_text("## 2026-12-29: `other` was undone\n")
    (d.DATA / "J01" / "source.txt").write_text("edited")
    with pytest.raises(SystemExit, match="changed after the job was opened"):
        d.run_job("J01")


def test_published_results_hold_no_text_from_the_job(data, monkeypatch):
    go(data, monkeypatch, Sessions(lost={2}))
    assert d.main(["publish"]) == 0
    text = d.PUBLISHED.read_text()
    assert json.loads(text)["decision"]["jobs"] == 1
    for private in ("Fact number", "value-", "What is fact", "values matter", str(data)):
        assert private not in text


@pytest.mark.parametrize("risk", d.analyze.RISK_CLASSES)
def test_a_tagged_loss_fails_the_lever_even_in_an_unfinished_job(data, monkeypatch, capsys, risk):
    key = [question(n, risk=risk if n == 3 else "none") for n in range(1, 21)]
    go(data, monkeypatch, Sessions(lost={3, 4}, key=[key]))
    assert d.read(d.DATA / "J01" / "scores" / "haiku-r1.json")["tagged_wrong"] == [risk]
    (d.DATA / "J01" / "scores" / "opus-r3.json").unlink()
    capsys.readouterr()
    assert d.main(["decide"]) == 0
    got = json.loads(capsys.readouterr().out)["decision"]
    assert got["jobs"] == 0 and got["tagged_wrong"] == 3 and got["verdict"].startswith("failed")


def test_an_untagged_loss_or_an_opus_loss_is_not_a_tagged_one(data, monkeypatch):
    go(data, monkeypatch, Sessions(lost={4}))
    score = d.DATA / "J01" / "scores" / "opus-r1.json"
    d.write(score, {**d.read(score), "tagged_wrong": ["security"]})
    assert d.lost_facts(d.job_folders()) == 0


def test_an_opus_digest_that_never_comes_stops_the_job_but_hides_no_lost_fact(
    data, monkeypatch, capsys
):
    key = [question(n, risk="security" if n == 3 else "none") for n in range(1, 21)]
    fake, tries = Sessions(lost={3}, key=[key]), []

    def stalls(kind, model, text, log, schema):
        if (kind, model) == ("digest", OPUS):
            tries.append(log.name)
            return {"subtype": "error_max_turns", "usage": usage()}
        return fake(kind, model, text, log, schema)

    with pytest.raises(d.trial.HarnessError, match="3 sessions ended without a digest"):
        go(data, monkeypatch, stalls)
    assert len(tries) == 9
    with pytest.raises(d.trial.HarnessError, match="stays unfinished"):
        d.run_job("J01")  # a resumed job gets no fresh tries
    assert len(tries) == 9 and not d.finished(d.DATA / "J01")
    capsys.readouterr()
    assert d.main(["decide"]) == 0
    got = json.loads(capsys.readouterr().out)["decision"]
    assert got["tagged_wrong"] == 3 and got["verdict"].startswith("failed")


def test_a_rerun_digest_counts_every_try_and_its_cost_across_resumes(data, monkeypatch):
    fake, seen = Sessions(), []

    def stalls_once(kind, model, text, log, schema):
        if log.name.startswith("digest-haiku-r2"):
            seen.append(log.name)
            if len(seen) == 1:
                return {"subtype": "error_max_turns", "usage": usage()}
            if len(seen) == 2:
                raise d.trial.UsageLimit("limit")
        return fake(kind, model, text, log, schema)

    with pytest.raises(d.trial.UsageLimit):
        go(data, monkeypatch, stalls_once)
    haiku = d.run_job("J01")["models"]["haiku"]
    assert haiku["correct"] == [20] * 3 and haiku["retries"] == 1
    once = cost.usage_cost(HAIKU, usage())
    assert haiku["usd"] == pytest.approx([once, 2 * once, once])


@pytest.mark.parametrize("name", ["haiku", "opus"])
def test_a_kill_after_a_good_last_try_keeps_its_digest(data, monkeypatch, name):
    fake, seen, real = Sessions(), [], d.write

    def third_time(kind, model, text, log, schema):
        if log.name.startswith(f"digest-{name}-r1"):
            seen.append(log.name)
            if len(seen) < 3:
                return {"subtype": "error_max_turns", "usage": usage()}
        return fake(kind, model, text, log, schema)

    def killed(path, content):
        if path.name == f"{name}-r1.md":
            raise OSError("killed")
        real(path, content)

    with monkeypatch.context() as patch:
        patch.setattr(d, "write", killed)
        with pytest.raises(OSError, match="killed"):
            go(data, monkeypatch, third_time)
    got = d.run_job("J01")["models"][name]
    assert len(seen) == 3  # no fourth session
    assert got["correct"] == [20] * 3 and got["retries"] == 2 and got["failed"] == 0


def test_a_claude_code_failure_is_not_the_models_try(data, monkeypatch):
    fake, seen = Sessions(), []

    def breaks(kind, model, text, log, schema):
        if log.name.startswith("digest-opus-r1"):
            seen.append(log.name)
            if len(seen) <= 4:
                raise d.trial.HarnessError("no result")
        return fake(kind, model, text, log, schema)

    with pytest.raises(d.trial.HarnessError, match="opus-r1: 3 sessions failed: no result"):
        go(data, monkeypatch, breaks)
    opus = d.run_job("J01")["models"]["opus"]
    assert opus["correct"] == [20] * 3 and opus["retries"] == 0


@pytest.mark.parametrize("numbers", [range(20), [1, *range(1, 20)]])
def test_answers_out_of_step_are_asked_again_not_marked_wrong(data, monkeypatch, numbers):
    fake = Sessions()

    def shifted(kind, model, text, log, schema):
        reply = fake(kind, model, text, log, schema)
        if kind == "answer" and log.stem.endswith("-a1"):
            for answer, n in zip(reply["structured_output"]["answers"], numbers, strict=True):
                answer["number"] = n
        return reply

    assert go(data, monkeypatch, shifted)["models"]["opus"]["correct"] == [20] * 3


def test_a_long_digest_is_cut_at_the_length_both_models_were_told(data, monkeypatch):
    assert d.cut("a  b\n") == "a  b\n"
    text = "\n".join(f"w{n}" for n in range(d.MAX_WORDS + 5))
    assert d.cut(text).split() == text.split()[: d.MAX_WORDS] and "\n" in d.cut(text)
    fake = Sessions()

    def long(kind, model, prompt, log, schema):
        reply = fake(kind, model, prompt, log, schema)
        if (kind, model) == ("digest", HAIKU):
            reply["result"] = "filler " * (d.MAX_WORDS - 1) + reply["result"]
        return reply

    haiku = go(data, monkeypatch, long)["models"]["haiku"]
    assert haiku["correct"] == [1] * 3 and haiku["words"] == [d.MAX_WORDS + 19] * 3


def test_a_missing_answer_is_wrong_even_if_the_marker_passes_it(data, monkeypatch):
    fake = Sessions()

    def forgets(kind, model, text, log, schema):
        reply = fake(kind, model, text, log, schema)
        if kind == "answer":
            reply["structured_output"]["answers"].pop(6)
        if kind == "grade":
            assert "Given: (no answer)" in text
            for mark in reply["structured_output"]["marks"]:
                mark["correct"] = True
        return reply

    got = go(data, monkeypatch, forgets)
    assert got["models"]["haiku"]["correct"] == [19] * 3
    assert d.read(d.DATA / "J01" / "scores" / "opus-r1.json")["correct"][6] is False


def test_two_runs_or_two_adds_at_once_are_refused(data, monkeypatch, capsys):
    monkeypatch.setattr(d, "session", Sessions())
    d.add(*files(data), "trial", NOW)
    with d.alone(d.DATA / "J01" / "run.lock"):
        assert d.main(["run", "J01"]) == 1
    with d.alone(d.DATA / "add.lock"), pytest.raises(d.trial.HarnessError, match="holds"):
        d.add(*files(data, extra="2\n"), "trial", NOW)
    assert "run.lock" in capsys.readouterr().err
    assert not (d.DATA / "J01" / "key.json").exists() and not (d.DATA / "J02").exists()


def test_a_deleted_jobs_number_is_never_used_again(data):
    for n in range(3):
        d.add(*files(data, extra=f"{n}\n"), "trial", NOW)
    shutil.rmtree(d.DATA / "J02")
    assert d.add(*files(data, extra="new\n"), "trial", NOW) == "J04"
    shutil.rmtree(d.DATA / "J04")  # the last one too
    assert d.add(*files(data, extra="newer\n"), "trial", NOW) == "J05" and d.opened() == 5


def test_one_source_may_serve_two_requests_and_may_hold_stray_bytes(data):
    source, request = files(data)
    d.add(source, request, "trial", NOW)
    request.write_text("Which values are odd?")
    assert d.add(source, request, "trial", NOW) == "J02"
    source.write_bytes(source.read_bytes() + b"\xff{x}</source>\r\n")
    assert d.add(source, request, "trial", NOW) == "J03"
    job = d.read(d.DATA / "J03" / "job.json")
    kept = (d.DATA / "J03" / "source.txt").read_bytes()
    assert job["label"] == "trial" and hashlib.sha256(kept).hexdigest() == job["source_sha256"]


def test_a_record_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    d.write(path, {"a": 1})
    monkeypatch.setattr(
        pathlib.Path, "replace", lambda *a: (_ for _ in ()).throw(OSError("killed"))
    )
    with pytest.raises(OSError, match="killed"):
        d.write(path, {"a": 2})
    assert d.read(path) == {"a": 1}


# --- the session itself ---------------------------------------------------------------------


def fake_claude(monkeypatch, *records, code=0):
    seen, real = {}, subprocess.run

    def run(cmd, **kw):
        if cmd[0] != "claude":
            return real(cmd, **kw)
        seen.update(cmd=cmd, **kw)
        kw["stdout"].write("".join(json.dumps(r) + "\n" for r in records))
        return subprocess.CompletedProcess(cmd, code, stderr="")

    monkeypatch.setattr(d.subprocess, "run", run)
    return seen


def ended(model=HAIKU, **over):
    return {"type": "result", "subtype": "success", "modelUsage": {model: {}}, **over}


def test_a_session_gets_its_text_on_stdin_no_tools_and_no_cache(data, monkeypatch):
    seen = fake_claude(monkeypatch, ended(result="ok"))
    assert d.session("digest", HAIKU, "the text", data / "l.jsonl", None)["result"] == "ok"
    cmd = seen["cmd"]
    assert seen["input"] == "the text" and "the text" not in cmd
    assert cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--effort") + 1] == "medium"
    assert cmd[cmd.index("--model") + 1] == HAIKU
    assert {"--restricted", "--safe-mode", "--strict-mcp-config"} <= set(cmd)
    assert "--no-session-persistence" in cmd and seen["cwd"] == d.DATA / "cwd"
    assert seen["env"]["DISABLE_PROMPT_CACHING"] == "1"


def test_another_model_in_the_session_is_a_harness_failure(data, monkeypatch):
    fake_claude(monkeypatch, ended(model=OPUS))
    with pytest.raises(d.trial.HarnessError, match="asked for claude-haiku-5-5"):
        d.session("digest", HAIKU, "t", data / "l.jsonl", None)


def test_a_line_separator_in_a_digest_does_not_lose_it(data, monkeypatch):
    def run(cmd, **kw):
        kw["stdout"].write(json.dumps(ended(result="a\u2028b\u0085c"), ensure_ascii=False) + "\n")
        return subprocess.CompletedProcess(cmd, 0, stderr="")

    monkeypatch.setattr(d.subprocess, "run", run)
    got = d.session("digest", HAIKU, "t", data / "l.jsonl", None)
    assert got["result"] == "a\u2028b\u0085c"


def test_a_usage_limit_stops_the_job_to_resume_later(data, monkeypatch, capsys):
    d.add(*files(data), "trial", NOW)
    fake_claude(monkeypatch, ended(is_error=True, result="You've hit your session limit"))
    assert d.main(["run", "J01"]) == 3
    assert "to resume" in capsys.readouterr().err
    assert not list(d.DATA.glob("J01/digests/*"))


# --- the decision ---------------------------------------------------------------------------


def summary(haiku=18, opus=18, usd=(0.01, 0.2)):
    def side(correct, dollars):
        marks = correct if isinstance(correct, list) else [correct] * 3
        return {"correct": marks, "usd": [dollars] * 3}

    return {
        "inputs": [d.inputs()],
        "models": {"haiku": side(haiku, usd[0]), "opus": side(opus, usd[1])},
    }


def test_the_lever_needs_quality_and_cost():
    got = d.decide([summary() for _ in range(12)], 0)
    assert got["lever"] and got["verdict"] == "non-inferior and cheaper"
    dear = d.decide([summary(usd=(0.2, 0.2)) for _ in range(12)], 0)
    assert not dear["lever"] and "not shown to be cheaper" in dear["verdict"]


@pytest.mark.parametrize(
    ("jobs", "lost", "verdict"),
    [
        ([summary() for _ in range(11)], 0, "11 of 12 jobs"),
        ([summary(haiku=16) for _ in range(12)], 0, "misses the margin"),
        ([summary() for _ in range(11)] + [summary(haiku=0)], 0, "misses the margin"),
        ([summary() for _ in range(12)], 1, "failed"),
        ([summary()], 1, "failed"),
        ([], 1, "failed"),
        ([], 0, "no finished job"),
    ],
)
def test_the_lever_stays_off(jobs, lost, verdict):
    got = d.decide(jobs, lost)
    assert not got["lever"] and verdict in got["verdict"]


@pytest.mark.parametrize(("opus", "lever"), [([19, 19, 18], True), ([19, 19, 19], False)])
def test_a_loss_of_exactly_the_margin_does_not_clear_it(opus, lever):
    # 18 of 20 against 19 of 20 is 0.05 worse, which floating-point shares put at 0.04999.
    assert d.decide([summary(opus=opus) for _ in range(12)], 0)["lever"] is lever


def mixed(marks):
    return [summary(haiku=[18 + m, 18, 18]) for m in marks]


def test_each_bound_alone_can_keep_the_lever_off(monkeypatch):
    jobs = [summary() for _ in range(12)]
    for name in ("bootstrap_lower", "t_lower"):
        with monkeypatch.context() as patch:
            patch.setattr(d.analyze, name, lambda *a, **k: -3.0)
            assert not d.decide(jobs, 0)["lever"], name


def test_the_bounds_are_the_registered_ones():
    marks = [-2, 0, 1, 0, -1, 0, 0, -2, 1, 0, 0, -1]
    got = d.decide(mixed(marks), 0)
    mean, sd = sum(marks) / 12, d.statistics.stdev(marks)
    assert got["t_lower"] == pytest.approx((mean - 1.79588 * sd / math.sqrt(12)) / 60, abs=1e-6)
    want = d.analyze.bootstrap_lower(marks, seed=20261221) / 60
    assert got["bootstrap_lower"] == want


def test_jobs_on_other_scripts_pool_only_once_a_deviation_names_them(data):
    jobs = [summary(), {**summary(), "inputs": ["0123456789abcdef"]}]
    with pytest.raises(SystemExit, match="0123456789abcdef"):
        d.decide(jobs, 0)
    d.DEVIATIONS.write_text("## 2026-12-28: J01 ran on `0123456789abcdef`\n")
    assert d.decide(jobs, 0)["jobs"] == 2


def test_the_inputs_hash_covers_every_rule(monkeypatch, tmp_path):
    names = {p.name for p in d.INPUTS}
    assert names == {
        "digest.py",
        "cost.py",
        "prompts",
        "analyze.py",
        "run.py",
        "PREREGISTRATION-step1.md",
    }
    copy, before = tmp_path / "analyze.py", d.inputs()
    copy.write_text((STEP1.parent / "analyze.py").read_text().replace("-0.05", "-0.50"))
    swapped = tuple(copy if p.name == "analyze.py" else p for p in d.INPUTS)
    monkeypatch.setattr(d, "INPUTS", swapped)
    assert d.inputs() != before


def test_the_median_bound_mirrors_the_lower_one():
    assert d.median_upper([0.1] * 12) == pytest.approx(0.1)
    assert d.median_upper([0.1] * 7 + [math.inf] * 5) == math.inf


def test_the_median_bound_uses_the_registered_seed_and_order_statistic(monkeypatch):
    # Few resamples of uneven ratios, so a neighbouring rank or another seed shows.
    monkeypatch.setattr(d.analyze, "RESAMPLES", 120)
    ratios = [n**2 / 97 for n in range(1, 13)]
    rng = d.random.Random(20261221)
    medians = sorted(
        d.statistics.median(ratios[rng.randrange(12)] for _ in range(12)) for _ in range(120)
    )
    assert medians[-7] < medians[-6] < medians[-5]
    assert d.median_upper(ratios) == medians[-6]


def test_the_registered_numbers():
    text = (STEP1.parent / "PREREGISTRATION-step1.md").read_text(encoding="utf-8")
    for stated in (
        f"first {d.JOBS} bulk",
        f"{d.MIN_TOKENS:,} tokens",
        f"over {d.MAX_TOKENS:,} tokens",
        f"divided by {d.CHARS_PER_TOKEN}",
        f"first {d.MAX_WORDS:,} words",
        f"{d.QUESTIONS} questions",
        f"{d.REPEATS} times",
        f"seed {d.SEED}",
        f"{d.analyze.RESAMPLES:,} resamples",
    ):
        assert stated in text, stated
    assert (d.analyze.MARGIN, d.analyze.ALPHA) == (-0.05, 0.05)
    assert d.DIGESTERS == {"haiku": HAIKU, "opus": OPUS} and d.EXAMINER == OPUS
    assert f"first {d.MAX_WORDS:,};" in (STEP1 / "prompts" / "digest.md").read_text()
