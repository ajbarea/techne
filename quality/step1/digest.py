"""Test 1 of budget mode, step 1: does a Haiku digest keep what an Opus digest keeps?

    uv run python quality/step1/digest.py add --source FILE --request FILE --label trial
    uv run python quality/step1/digest.py run J01       # key, 3 digests a model, scores
    uv run python quality/step1/digest.py decide        # the registered decision
    uv run python quality/step1/digest.py publish       # scores, counts and costs only

Each session is one `claude -p` call with no tools: the source travels in the prompt, so both
models read the same bytes and nothing else. Prompt caching is off, so a repeat never costs
less than the first digest. Jobs stay private under ~/.local/state/techne-quality/step1; a run
that stops (a usage limit, a crash) resumes where it stopped. The work a job was opened for
uses digests/haiku-r1.md, which `run` writes first. Rules: quality/PREREGISTRATION-step1.md.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import datetime
import fcntl
import hashlib
import json
import math
import os
import pathlib
import random
import re
import statistics
import subprocess
import sys
from collections.abc import Callable, Generator, Sequence
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import analyze  # noqa: E402
import cost  # noqa: E402
import run as trial  # noqa: E402

DATA = pathlib.Path.home() / ".local/state/techne-quality/step1"
PUBLISHED = HERE.parent / "results" / "step1" / "jobs.json"
DEVIATIONS = HERE.parent / "DEVIATIONS.md"
# Every file a result depends on besides the models.
INPUTS = (
    HERE / "digest.py",
    HERE / "cost.py",
    HERE / "prompts",
    HERE.parent / "analyze.py",
    HERE.parent / "run.py",
    HERE.parent / "PREREGISTRATION-step1.md",
)

# research(2026-12): `medium` is both models' API default and the level Anthropic's effort page
# says to start from (platform.claude.com/docs/en/build-with-claude/effort). The key is the
# yardstick, so it gets `high`.
DIGESTERS = {"haiku": "claude-haiku-5-5", "opus": "claude-opus-5-5"}
EXAMINER = "claude-opus-5-5"
EFFORT = {"key": "high", "digest": "medium", "answer": "medium", "grade": "medium"}
REPEATS, QUESTIONS, JOBS = 3, 20, 12
SEED = 20261221
# The registered floor of 20,000 source tokens, at the 2.5 characters a token Anthropic gives
# for these models (1M tokens is about 2.5M characters), so it is known before any session.
MIN_TOKENS, CHARS_PER_TOKEN = 20_000, 2.5
MAX_TOKENS = 800_000  # leaves room in the 1M window for a denser source and the reply
EASTERN = ZoneInfo("America/New_York")
START = datetime.datetime(2027, 1, 11, 13, tzinfo=EASTERN)
END = datetime.datetime(2027, 1, 25, 13, tzinfo=EASTERN)
TIMEOUT, TURNS, ATTEMPTS, KEY_ROUNDS = 30 * 60, 5, 3, 5
AT_ONCE = 3  # more sessions starting together can stall the network under WSL
RISKS = ("none", *analyze.RISK_CLASSES)
MIN_QUOTE = 8
MAX_WORDS = 1500  # the digest prompt says the rest is cut
MARKS = REPEATS * QUESTIONS  # marks behind one model's score on one job


def listing(name: str, **fields: dict) -> dict:
    item = {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {name: {"type": "array", "items": item}},
        "required": [name],
        "additionalProperties": False,
    }


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
KEY_SCHEMA = listing(
    "questions",
    question=TEXT,
    answer=TEXT,
    quote=TEXT,
    risk={"type": "string", "enum": list(RISKS)},
)
ANSWER_SCHEMA = listing("answers", number=NUMBER, answer=TEXT)
GRADE_SCHEMA = listing("marks", number=NUMBER, correct={"type": "boolean"})


def write(path: pathlib.Path, data: dict | str) -> None:
    """Write PATH whole or not at all, so a killed run never leaves half a record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data, indent=1) + "\n"
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


def read(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@contextlib.contextmanager
def alone(path: pathlib.Path) -> Generator[None]:
    """Hold PATH's lock, or stop: two runs on one job would each write their own key."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise trial.HarnessError(f"another digest.py holds {path}: wait for it") from None
        yield


def prompt(name: str, **fields: object) -> str:
    return (HERE / "prompts" / f"{name}.md").read_text(encoding="utf-8").format(**fields)


def session(kind: str, model: str, text: str, log: pathlib.Path, schema: dict | None) -> dict:
    """One tool-free session on TEXT; returns its result event. Raises when the harness, not
    the model, failed (run.classify), or when any other model answered."""
    cwd = DATA / "cwd"  # one empty folder for every session, so its name says nothing
    cwd.mkdir(parents=True, exist_ok=True)
    cmd = ["claude", "-p", "--model", model, "--effort", EFFORT[kind], "--tools", ""]
    cmd += ["--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"]
    cmd += ["--system-prompt", prompt("system").strip(), "--max-turns", str(TURNS)]
    cmd += ["--output-format", "stream-json", "--verbose"]
    if schema:
        cmd += ["--json-schema", json.dumps(schema)]
    log.parent.mkdir(parents=True, exist_ok=True)
    err = ""
    with log.open("w", encoding="utf-8") as out:
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env={**trial.clean_env(), "DISABLE_PROMPT_CACHING": "1"},
                input=text,
                stdout=out,
                stderr=subprocess.PIPE,
                text=True,
                timeout=TIMEOUT,
                check=False,
            )
            err = proc.stderr[-500:] if proc.returncode else ""
        except subprocess.TimeoutExpired:
            err = "timeout"
    records = []
    for line in log.read_text(encoding="utf-8").split("\n"):
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a line cut short by a timeout
    results = [r for r in records if r.get("type") == "result"]
    if err == "timeout" and records and records[-1].get("subtype") == "api_retry":
        raise trial.UsageLimit("timed out while Claude Code was retrying the API")
    result = results[-1] if results else {}
    trial.classify(result, err)
    used = set(result.get("modelUsage") or {})
    if used - {model}:
        raise trial.HarnessError(f"asked for {model}, but {sorted(used)} ran")
    return result


def spent(model: str, result: dict) -> dict:
    """RESULT's tokens and list price; the cost is None when the session reported no usage."""
    usage = result.get("usage")
    if not usage:
        return {"usd": None}
    return {"usd": cost.usage_cost(model, usage), **cost.all_tokens(usage)}


def structured(
    kind: str, text: str, log: pathlib.Path, schema: dict, accept: Callable[[dict], str]
) -> tuple[dict, list[dict]]:
    """An examiner session's structured output once ACCEPT finds no fault in it, and what every
    attempt cost. The examiner is part of the instrument, so a bad reply is asked again."""
    costs, fault = [], ""
    for attempt in range(1, ATTEMPTS + 1):
        path = log.with_name(f"{log.stem}-a{attempt}.jsonl")
        try:
            result = session(kind, EXAMINER, text, path, schema)
        except trial.UsageLimit:
            raise
        except trial.HarnessError as exc:
            fault = str(exc)
            continue
        costs.append(spent(EXAMINER, result))
        reply = result.get("structured_output")
        if not reply:
            fault = "no structured output"
        elif not (fault := accept(reply)):
            return reply, costs
    raise trial.HarnessError(f"{log.stem}: {ATTEMPTS} attempts failed; the last: {fault}")


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def quoted(question: dict, source: str) -> bool:
    """Whether the question's quote is in SOURCE (already squashed), whitespace aside."""
    quote = squash(question["quote"])
    return len(quote) >= MIN_QUOTE and quote in source


def write_key(folder: pathlib.Path, source: str, request: str) -> dict:
    """The job's 20 questions, frozen in key.json before any digest exists."""
    path = folder / "key.json"
    if path.exists():
        return read(path)
    if any((folder / "digests").glob("*")):
        raise trial.HarnessError(f"{folder.name} holds digests but no key: open a new job")
    flat, kept, costs, replaced = squash(source), [], [], 0
    for turn in range(1, KEY_ROUNDS + 1):
        listed = "\n".join(f"- {q['question']}" for q in kept)
        text = prompt(
            "key",
            count=QUESTIONS - len(kept),
            kept=f"\nThese questions are already written; do not repeat them:\n\n{listed}\n"
            if kept
            else "",
            request=request,
            source=source,
        )
        reply, paid = structured(
            "key", text, folder / "logs" / f"key-{turn}", KEY_SCHEMA, lambda r: ""
        )
        costs += paid
        for q in reply["questions"]:
            if len(kept) == QUESTIONS:
                break
            if squash(q["question"]) in {squash(k["question"]) for k in kept}:
                continue
            if quoted(q, flat):
                kept.append(q)
            else:
                replaced += 1
        if len(kept) == QUESTIONS:
            key = {"questions": kept, "replaced": replaced, "costs": costs}
            write(path, key)
            return key
    raise trial.HarnessError(
        f"{folder.name}: {len(kept)} of {QUESTIONS} questions had a quote in the source after"
        f" {KEY_ROUNDS} rounds"
    )


def cut(text: str) -> str:
    """TEXT's first MAX_WORDS words, its layout kept."""
    words = list(re.finditer(r"\S+", text))
    return text if len(words) <= MAX_WORDS else text[: words[MAX_WORDS - 1].end()]


def write_digest(folder: pathlib.Path, name: str, rep: int, source: str, request: str) -> dict:
    """One digest, cut to the length both models were told. A session that ends without one is
    kept in tries.json with its cost and run again, ATTEMPTS sessions in all however often the
    job is resumed. After that, Haiku's counts as empty (score 0); Opus's stops the job, since
    a zero for the reference would favour Haiku. The digest's cost includes its failed tries."""
    path = folder / "digests" / f"{name}-r{rep}.json"
    if path.exists():
        return read(path)
    model = DIGESTERS[name]
    text = prompt("digest", request=request, source=source)
    kept = path.with_suffix(".tries.json")
    tries: list[dict] = read(kept)["tries"] if kept.exists() else []
    # A kill after a good try and before its record must not cost the model that digest.
    digest, errors = tries[-1]["digest"] if tries else "", 0
    while not digest and len(tries) < ATTEMPTS:
        log = folder / "logs" / f"digest-{name}-r{rep}-a{len(tries) + 1}-{errors + 1}.jsonl"
        try:
            result = session("digest", model, text, log, None)
        except trial.UsageLimit:
            raise
        except trial.HarnessError as exc:  # Claude Code failed, not the model: not a try
            errors += 1
            if errors == ATTEMPTS:
                raise trial.HarnessError(f"{path.stem}: {errors} sessions failed: {exc}") from exc
            continue
        ended = str(result.get("subtype") or "timeout")
        digest = str(result.get("result") or "").strip() if ended == "success" else ""
        tries.append({"ended": ended, "digest": digest, **spent(model, result)})
        write(kept, {"tries": tries})
    if not digest and name != "haiku":
        raise trial.HarnessError(
            f"{path.stem}: {ATTEMPTS} sessions ended without a digest; the job stays unfinished"
        )
    costs = [t["usd"] for t in tries]
    record = {
        "model": model,
        "digest": cut(digest),
        "words": len(digest.split()),
        "usd": None if None in costs else sum(costs),
        "retries": len(tries) - bool(digest),
    }
    write(path.with_suffix(".md"), record["digest"] + "\n")
    write(path, record)
    return record


def numbered(reply: dict, field: str) -> str:
    """Why REPLY's FIELD does not cover each question once, or nothing."""
    have = sorted(x["number"] for x in reply[field])
    want = list(range(1, QUESTIONS + 1))
    return "" if have == want else f"{field} numbered {have}, not 1 to {QUESTIONS}"


NO_ANSWER = "(no answer)"


def misnumbered(reply: dict) -> str:
    """Why REPLY's answers cannot be matched to questions, or nothing. An absent number is a
    missing answer, which is wrong; a repeated or unknown one means the list is out of step."""
    have = [a["number"] for a in reply["answers"]]
    if len(set(have)) < len(have) or not set(have) <= set(range(1, QUESTIONS + 1)):
        return f"answers numbered {have}"
    return ""


def score(folder: pathlib.Path, name: str, rep: int, key: dict, digest: str) -> dict:
    """Answer the key's questions from DIGEST alone, then mark the answers. The answerer sees
    no key, the marker no digest, and neither the source or the model's name."""
    path = folder / "scores" / f"{name}-r{rep}.json"
    if path.exists():
        return read(path)
    questions, costs = key["questions"], []
    correct = [False] * QUESTIONS
    if digest:
        asked = "\n".join(f"{n}. {q['question']}" for n, q in enumerate(questions, 1))
        reply, paid = structured(
            "answer",
            prompt("answer", digest=digest, questions=asked),
            folder / "logs" / f"answer-{name}-r{rep}",
            ANSWER_SCHEMA,
            misnumbered,
        )
        costs += paid
        given = {a["number"]: a["answer"] for a in reply["answers"]}
        pairs = "\n\n".join(
            f"{n}. Question: {q['question']}\nExpected: {q['answer']}\n"
            f"Given: {given.get(n, NO_ANSWER)}"
            for n, q in enumerate(questions, 1)
        )
        reply, paid = structured(
            "grade",
            prompt("grade", answers=pairs),
            folder / "logs" / f"grade-{name}-r{rep}",
            GRADE_SCHEMA,
            lambda r: numbered(r, "marks"),
        )
        costs += paid
        marks = {m["number"]: m["correct"] for m in reply["marks"]}
        # A missing answer is wrong whatever the marker says.
        correct = [n in given and marks[n] for n in range(1, QUESTIONS + 1)]
    record = {
        "correct": correct,
        "tagged_wrong": [
            q["risk"]
            for q, ok in zip(questions, correct, strict=True)
            if q["risk"] != "none" and not ok
        ],
        "costs": costs,
    }
    write(path, record)
    return record


def inputs() -> str:
    """A hash of INPUTS, so a changed margin, prompt, rule or price never passes unseen."""
    return trial.digest(*INPUTS)


def unexplained(hashes: Sequence[str]) -> list[str]:
    """Those of HASHES that are neither the present inputs nor named in DEVIATIONS.md."""
    noted = DEVIATIONS.read_text(encoding="utf-8")
    return sorted(h for h in set(hashes) if h != inputs() and h not in noted)


def uncommitted() -> str:
    """Changes to INPUTS that no commit holds: digests are written from a commit only."""
    status = ["git", "status", "--porcelain", "--", *map(str, INPUTS)]
    return trial.sh(status, cwd=trial.ROOT).stdout.strip()


def job_folders() -> list[pathlib.Path]:
    return sorted(p.parent for p in DATA.glob("J[0-9][0-9]/job.json"))


def opened() -> int:
    """How many jobs were ever opened, deleted ones included."""
    counter = DATA / "last-job.json"
    return read(counter)["last"] if counter.exists() else 0


def add(source: pathlib.Path, request: pathlib.Path, label: str, now: datetime.datetime) -> str:
    """Open the next job, or say why it is not one of the trial's."""
    # A log may hold stray bytes; both models read the same replacement characters.
    text = source.read_text(encoding="utf-8", errors="replace")
    ask = request.read_text(encoding="utf-8").strip() + "\n"
    size = len(text) / CHARS_PER_TOKEN
    if not START <= now < END:
        raise SystemExit(f"the trial takes jobs from {START:%m-%d %H:%M} to {END:%m-%d %H:%M}")
    if not ask.strip():
        raise SystemExit(f"{request} is empty: say what the digest must answer")
    if not MIN_TOKENS <= size <= MAX_TOKENS:
        raise SystemExit(
            f"{source} is about {size:,.0f} tokens; a job has {MIN_TOKENS:,} to {MAX_TOKENS:,}"
        )
    sha = hashlib.sha256(text.encode()).hexdigest()
    with alone(DATA / "add.lock"):
        folders = sorted(DATA.glob("J[0-9][0-9]"))
        # A number is used once, even if its job is deleted: no job can be swapped for another.
        last = max(opened(), int(folders[-1].name[1:]) if folders else 0)
        if last >= JOBS:
            raise SystemExit(f"all {JOBS} jobs are taken: Opus reads this one")
        for folder in job_folders():
            same = read(folder / "job.json")["source_sha256"] == sha
            if same and (folder / "request.txt").read_text(encoding="utf-8") == ask:
                raise SystemExit(f"{folder.name} is already this source and request")
        name = f"J{last + 1:02d}"
        write(DATA / "last-job.json", {"last": last + 1})
        (DATA / name).mkdir()
        write(DATA / name / "source.txt", text)
        write(DATA / name / "request.txt", ask)
        job = {"added": now.isoformat(), "label": label, "source_sha256": sha}
        write(DATA / name / "job.json", {**job, "source_tokens": round(size)})
    return name


def run_job(name: str) -> dict:
    """Key, digests and scores for one job, resumed from whatever is already on disk."""
    folder = DATA / name
    if not (folder / "job.json").exists():
        raise SystemExit(f"no job {name}: open it with `add`")
    if dirty := uncommitted():
        raise SystemExit(f"commit the trial's files first; digests need a commit:\n{dirty}")
    with alone(folder / "run.lock"):
        return run_alone(folder)


def run_alone(folder: pathlib.Path) -> dict:
    job = read(folder / "job.json")
    if old := unexplained(job.get("inputs", [])):
        raise SystemExit(
            f"{folder.name} was started with other scripts, prompts or rules ({', '.join(old)}):"
            " restore them, or name that hash and the change in quality/DEVIATIONS.md"
        )
    job["inputs"] = sorted({*job.get("inputs", []), inputs()})
    job.setdefault("commit", trial.git(trial.ROOT, "rev-parse", "HEAD").strip())
    # Updates land during the two weeks; each version a job ran on is reported, not refused.
    job["claude_code"] = sorted({*job.get("claude_code", []), trial.claude_version()})
    write(folder / "job.json", job)
    source = (folder / "source.txt").read_text(encoding="utf-8")
    if hashlib.sha256(source.encode()).hexdigest() != job["source_sha256"]:
        raise SystemExit(f"{folder / 'source.txt'} changed after the job was opened")
    request = (folder / "request.txt").read_text(encoding="utf-8").strip()
    key = write_key(folder, source, request)
    pairs = [(model, rep) for rep in range(1, REPEATS + 1) for model in DIGESTERS]

    def digest_and_score(pair: tuple[str, int]) -> None:
        text = write_digest(folder, *pair, source, request)["digest"]
        if pair == ("haiku", 1):
            print(f"for the work: {folder / 'digests' / 'haiku-r1.md'}", flush=True)
        score(folder, *pair, key, text)

    # Sessions share nothing and caching is off, so running some at once changes no result.
    # One pair's failure leaves the others to finish: a lost tagged fact must still be seen
    # when an Opus digest stops the job. A usage limit stops everything, to resume later.
    failures = []
    with concurrent.futures.ThreadPoolExecutor(AT_ONCE) as pool:
        for future in [pool.submit(digest_and_score, pair) for pair in pairs]:
            try:
                future.result()
            except trial.UsageLimit:
                pool.shutdown(wait=True, cancel_futures=True)
                raise
            except trial.HarnessError as exc:
                failures.append(str(exc))
    if failures:
        raise trial.HarnessError("; ".join(failures))
    return summary(folder)


def summary(folder: pathlib.Path) -> dict:
    """A finished job's numbers, with nothing from its source, request, questions or digests."""
    job, key = read(folder / "job.json"), read(folder / "key.json")
    out = {
        "job": folder.name,
        **{k: job[k] for k in ("source_tokens", "inputs", "claude_code", "commit")},
        "tagged_questions": sum(q["risk"] != "none" for q in key["questions"]),
        "questions_replaced": key["replaced"],
        "models": {},
    }
    paid = list(key["costs"])
    for name in DIGESTERS:
        pairs = [
            (
                read(folder / "digests" / f"{name}-r{rep}.json"),
                read(folder / "scores" / f"{name}-r{rep}.json"),
            )
            for rep in range(1, REPEATS + 1)
        ]
        paid += [c for _, s in pairs for c in s["costs"]]
        out["models"][name] = {
            "correct": [sum(s["correct"]) for _, s in pairs],
            "tagged_wrong": sum(len(s["tagged_wrong"]) for _, s in pairs),
            "usd": [d["usd"] for d, _ in pairs],
            "words": [d["words"] for d, _ in pairs],
            "failed": sum(not d["digest"] for d, _ in pairs),
            "retries": sum(d["retries"] for d, _ in pairs),
        }
    out["overhead_usd"] = sum(c["usd"] or 0 for c in paid)
    return out


def finished(folder: pathlib.Path) -> bool:
    names = [f"{m}-r{r}.json" for m in DIGESTERS for r in range(1, REPEATS + 1)]
    return all((folder / "scores" / n).exists() for n in names)


def cost_ratio(job: dict) -> float:
    """Haiku's median digest cost over Opus's. An unknown cost makes Haiku infinitely dearer:
    dropping the job would favour whichever model times out."""
    costs = [job["models"][m]["usd"] for m in ("haiku", "opus")]
    if any(c is None for side in costs for c in side):
        return math.inf
    haiku, opus = (statistics.median(side) for side in costs)
    return haiku / opus if opus > 0 else math.inf


def median_upper(ratios: Sequence[float]) -> float:
    """One-sided 95% upper bound of the median, by the registered job-level bootstrap."""
    rng, n = random.Random(SEED), len(ratios)
    medians = sorted(
        statistics.median(ratios[rng.randrange(n)] for _ in range(n))
        for _ in range(analyze.RESAMPLES)
    )
    # The mirror image of analyze.bootstrap_lower's order statistic.
    return medians[analyze.RESAMPLES - math.floor(analyze.ALPHA * analyze.RESAMPLES)]


def lost_facts(folders: Sequence[pathlib.Path]) -> int:
    """Tagged facts any Haiku digest lost, in unfinished jobs too: one fails the lever at once."""
    scores = [p for folder in folders for p in folder.glob("scores/haiku-r*.json")]
    return sum(len(read(p)["tagged_wrong"]) for p in scores)


def decide(jobs: list[dict], lost: int) -> dict:
    """The registered decision over finished JOBS (their summaries), LOST counting the tagged
    facts Haiku lost in any job."""
    failed = "failed: a Haiku digest lost a security, destructive or governance fact"
    if not jobs:
        verdict = failed if lost else "inconclusive: no finished job"
        return {"jobs": 0, "tagged_wrong": lost, "lever": False, "verdict": verdict}
    if old := unexplained([h for j in jobs for h in j["inputs"]]):
        raise SystemExit(
            f"jobs ran on other scripts, prompts or rules ({', '.join(old)}): name each hash and"
            " its change in quality/DEVIATIONS.md first"
        )
    # Whole marks, not shares: -3 marks of 60 is exactly the margin, while 0.90 - 0.95 is not.
    marks = [
        sum(j["models"]["haiku"]["correct"]) - sum(j["models"]["opus"]["correct"]) for j in jobs
    ]
    margin = round(analyze.MARGIN * MARKS)
    boot, t_low = analyze.bootstrap_lower(marks, seed=SEED), analyze.t_lower(marks)
    ratios = [cost_ratio(j) for j in jobs]
    out = {
        "jobs": len(jobs),
        "differences": [m / MARKS for m in marks],
        "mean_difference": statistics.fmean(marks) / MARKS,
        "sd_difference": statistics.stdev(marks) / MARKS if len(marks) > 1 else None,
        "bootstrap_lower": boot / MARKS,
        "t_lower": t_low / MARKS,
        "tagged_wrong": lost,
        "median_cost_ratio": statistics.median(ratios),
        "cost_ratio_upper": median_upper(ratios),
        "lever": False,
    }
    if lost:
        out["verdict"] = failed
    elif len(jobs) < JOBS:
        out["verdict"] = f"inconclusive: {len(jobs)} of {JOBS} jobs finished"
    elif not (boot > margin and t_low > margin):
        out["verdict"] = "inconclusive: a lower bound misses the margin"
    elif not out["cost_ratio_upper"] < 1:
        out["verdict"] = "non-inferior, but not shown to be cheaper"
    else:
        out["verdict"], out["lever"] = "non-inferior and cheaper", True
    return out


def plain(value: object) -> object:
    """VALUE with infinities as strings: JSON has none."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return str(value) if isinstance(value, float) and math.isinf(value) else value


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # sources and digests are private to this user
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    sub = ap.add_subparsers(dest="command", required=True)
    new = sub.add_parser("add", help="open the next job")
    new.add_argument("--source", type=pathlib.Path, required=True)
    new.add_argument("--request", type=pathlib.Path, required=True)
    new.add_argument(
        "--label",
        choices=["trial"],
        required=True,
        help="confirms the job was labelled in the trial, not excluded, before it started",
    )
    sub.add_parser("run", help="run or resume a job").add_argument("job")
    sub.add_parser("decide", help="the registered decision so far")
    sub.add_parser("publish", help="write scores, counts and costs to quality/results/step1")
    args = ap.parse_args(argv)
    try:
        if args.command == "add":
            print(add(args.source, args.request, args.label, datetime.datetime.now(EASTERN)))
            return 0
        if args.command == "run":
            print(json.dumps(plain(run_job(args.job)), indent=1))
            return 0
        folders = job_folders()
        jobs = [summary(f) for f in folders if finished(f)]
        result = {"decision": decide(jobs, lost_facts(folders)), "opened": opened()}
        if args.command == "publish":
            write(PUBLISHED, plain({**result, "jobs": jobs}))  # ty: ignore[invalid-argument-type]
        print(json.dumps(plain(result), indent=1))
        return 0
    except trial.UsageLimit as exc:
        print(f"usage limit or API error; run the same command to resume: {exc}", file=sys.stderr)
        return 3
    except trial.HarnessError as exc:
        print(f"digest.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
