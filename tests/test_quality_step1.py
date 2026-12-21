"""quality/step1 runs and decides budget mode's Test 1, and prices jobs, as registered."""

from __future__ import annotations

import datetime
import json
import math
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "quality" / "step1"))
import cost  # ty: ignore[import-not-found]
import digest as d  # ty: ignore[import-not-found]

STEP1 = d.HERE

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
NOW = datetime.datetime(2026, 12, 22, 9, tzinfo=d.EASTERN)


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
    notice = json.dumps({"type": "assistant", "message": {"id": "n", "model": "<synthetic>"}})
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
        d.add(*files(data, 49_999), NOW)
    for when in (d.START - datetime.timedelta(seconds=1), d.END):
        with pytest.raises(SystemExit, match="takes jobs from"):
            d.add(*files(data), when)
    assert d.add(*files(data), d.START) == "J01"


def test_an_empty_request_a_repeated_source_and_a_13th_job_are_refused(data):
    source, request = files(data)
    request.write_text(" \n")
    with pytest.raises(SystemExit, match="is empty"):
        d.add(source, request, NOW)
    d.add(*files(data), NOW)
    with pytest.raises(SystemExit, match="J01 already has this source"):
        d.add(*files(data), NOW)
    for n in range(2, 13):
        assert d.add(*files(data, extra=f"{n}\n"), NOW) == f"J{n:02d}"
    with pytest.raises(SystemExit, match="all 12 jobs are taken"):
        d.add(*files(data, extra="13\n"), NOW)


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
    name = d.add(*files(data), NOW)
    return d.run_job(name)


def test_a_job_scores_both_models_against_one_frozen_key(data, monkeypatch):
    fake = Sessions(lost={3, 4})
    got = go(data, monkeypatch, fake)
    assert got["models"]["haiku"]["scores"] == [0.9] * 3
    assert got["models"]["opus"]["scores"] == [1.0] * 3
    kinds = [k for k, _, _ in fake.calls]
    assert kinds[:7] == ["key"] + ["digest"] * 6  # the key first, every digest before a score
    assert sorted(kinds[7:]) == ["answer"] * 6 + ["grade"] * 6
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
    assert got["models"]["haiku"]["scores"] == [0.0] * 3
    assert got["models"]["haiku"]["failed"] == 3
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
    d.add(*files(data), NOW)
    monkeypatch.setattr(d, "uncommitted", lambda: " M quality/step1/digest.py")
    with pytest.raises(SystemExit, match="commit quality/step1 first"):
        d.run_job("J01")
    monkeypatch.setattr(d, "uncommitted", lambda: "")
    d.run_job("J01")
    monkeypatch.setattr(d, "inputs", lambda: "other")
    with pytest.raises(SystemExit, match="other scripts or prompts"):
        d.run_job("J01")
    monkeypatch.undo()
    monkeypatch.setattr(d, "DATA", data / "step1")
    monkeypatch.setattr(d, "uncommitted", lambda: "")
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
    assert seen["env"]["DISABLE_PROMPT_CACHING"] == "1"


def test_another_model_in_the_session_is_a_harness_failure(data, monkeypatch):
    fake_claude(monkeypatch, ended(model=OPUS))
    with pytest.raises(d.trial.HarnessError, match="asked for claude-haiku-5-5"):
        d.session("digest", HAIKU, "t", data / "l.jsonl", None)


def test_a_usage_limit_stops_the_job_to_resume_later(data, monkeypatch, capsys):
    d.add(*files(data), NOW)
    fake_claude(monkeypatch, ended(is_error=True, result="You've hit your session limit"))
    assert d.main(["run", "J01"]) == 3
    assert "to resume" in capsys.readouterr().err
    assert not list(d.DATA.glob("J01/digests/*"))


# --- the decision ---------------------------------------------------------------------------


def summary(haiku=0.9, opus=0.9, tagged=0, usd=(0.01, 0.2)):
    side = {"tagged_wrong": 0}
    return {
        "inputs": "h",
        "models": {
            "haiku": {**side, "scores": [haiku] * 3, "tagged_wrong": tagged, "usd": [usd[0]] * 3},
            "opus": {**side, "scores": [opus] * 3, "usd": [usd[1]] * 3},
        },
    }


def test_the_lever_needs_quality_and_cost():
    got = d.decide([summary() for _ in range(12)])
    assert got["lever"] and got["verdict"] == "non-inferior and cheaper"
    dear = d.decide([summary(usd=(0.2, 0.2)) for _ in range(12)])
    assert not dear["lever"] and "not shown to be cheaper" in dear["verdict"]


@pytest.mark.parametrize(
    ("jobs", "verdict"),
    [
        ([summary() for _ in range(11)], "11 of 12 jobs"),
        ([summary(haiku=0.85) for _ in range(12)], "misses the margin"),
        ([summary() for _ in range(11)] + [summary(haiku=0.0)], "misses the margin"),
        ([summary() for _ in range(11)] + [summary(tagged=1)], "failed"),
        ([summary(tagged=1)], "failed"),
        ([], "no finished job"),
    ],
)
def test_the_lever_stays_off(jobs, verdict):
    got = d.decide(jobs)
    assert not got["lever"] and verdict in got["verdict"]


def test_an_opus_loss_on_a_tagged_fact_does_not_fail_the_lever():
    jobs = [summary() for _ in range(12)]
    jobs[0]["models"]["opus"]["tagged_wrong"] = 2
    assert d.decide(jobs)["lever"]


def test_jobs_on_different_scripts_are_never_pooled():
    with pytest.raises(SystemExit, match=r"DEVIATIONS\.md"):
        d.decide([summary(), {**summary(), "inputs": "other"}])


def test_the_median_bound_moves_with_a_dear_minority():
    assert d.median_upper([0.1] * 12) == pytest.approx(0.1)
    assert d.median_upper([0.1] * 7 + [math.inf] * 5) == math.inf


def test_the_registered_numbers():
    text = (STEP1.parent / "PREREGISTRATION-step1.md").read_text(encoding="utf-8")
    for stated in (
        f"first {d.JOBS} bulk",
        f"{d.MIN_TOKENS:,} tokens",
        f"{d.QUESTIONS} questions",
        f"{d.REPEATS} times",
        f"seed {d.SEED}",
        f"{d.analyze.RESAMPLES:,} resamples",
    ):
        assert stated in text
    assert (d.analyze.MARGIN, d.analyze.ALPHA) == (-0.05, 0.05)
