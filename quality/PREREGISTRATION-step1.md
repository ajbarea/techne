<!-- budget: 1450 words -->
# Budget mode, step 1: pre-registration

Registered 2026-12-21, before any Test 1 run; re-dated 2026-12-22, before any Test 1 digest (see `DEVIATIONS.md`). Nothing here changes after the first digest is written. A deviation goes in `quality/DEVIATIONS.md`, dated, with its reason.

This is a separate study from [PREREGISTRATION.md](PREREGISTRATION.md), which tests Sonnet as the author and stays as registered. In step 1, Opus still orchestrates, writes and reviews everything. Only two levers are switched on. Work uses Haiku's first digest until Test 1 is decided, or the period ends; Haiku reading then stops unless Test 1 passed.

## Question

Do the two levers save usage on real work without losing information the work needs?

1. **Haiku for bulk reading.** A Haiku subagent reads long, read-only material (logs, many files, long web pages) and returns a digest. Anthropic's cost guide suggests Haiku for simple subagent tasks ([Claude Code docs](https://code.claude.com/docs/en/costs)).
2. **A pace guard.** On day *n* of the usage week (24-hour days from the reset), no new job starts while the account's meter, excluded work included, is above 14 × *n* percent. A running job is never stopped.

## Period and arms

- **Budget arm:** one subscription account, from Mon 2027-01-11 13:00 to Mon 2027-01-25 13:00 (US Eastern).
- **Normal arm:** a second account with neither lever, from Wed 2027-01-13 13:00 to Wed 2027-01-27 13:00, two whole usage weeks from its own Wednesday reset.
- **Earlier period:** the budget account's own finished jobs from 2026-12-07 13:00 to 2026-12-21 13:00, the last two weeks before the holiday promotion.

## What is excluded

- **Shared research work.** Anything a research collaborator will read, run or merge stays on normal mode on both accounts, is never paced, and is left out of every number. No trial run uses the shared cluster or a team repository.
- **Risk classes.** Security, destructive-operation and governance material is never given to Haiku. Those classes stay on normal mode whatever the result.

## Test 1: does a Haiku digest keep what an Opus digest keeps?

**Task set.** The first 12 bulk-reading jobs on the budget account that are read-only, not excluded above, and at least 20,000 tokens of source. They are taken in order.

**Procedure, for each job:**

1. The source is saved to a file, so both models read the same bytes.
2. A fresh Opus session, which sees the source and the job's request but no digest, writes 20 questions the request needs answered. Each answer quotes its line in the source. A script checks that every quote is in the source; a question whose quote is not there is replaced before any digest is scored.
3. Haiku 5.5 and Opus 5.5 each write a digest from the same prompt, 3 times, in fresh sessions. Neither sees the questions.
4. A fresh Opus session answers the 20 questions from one digest, without the key, source or model name. A second, blind to the model, marks them against the key; a missing answer is wrong.

**Measure.** A digest's score is its share of correct answers. For job *t*, *d_t* is Haiku's mean score minus Opus's.

**Decision.** Haiku digests are non-inferior when the one-sided 95% lower bound on the mean of *d_t* is above −0.05. As in the main registration, both a job-level percentile bootstrap (10,000 resamples, seed 20261221) and a t interval must clear the margin.

**Zero-regression rule.** The key's author tags each security, destructive-operation or governance fact. If a question on a tagged fact is marked wrong for any Haiku digest, the lever fails, whatever the mean says.

**Cost.** For each job, the ratio is Haiku's median digest cost over Opus's. The lever is cheaper when the one-sided 95% upper bound on the median ratio (same bootstrap) is below 1.

**Power.** With 12 jobs, the t interval has 80% power at a true difference of 0 only if the standard deviation of *d_t* is at most 0.065. If either bound misses the margin, or fewer than 12 jobs arrive, the result is **inconclusive** and Opus keeps the reading. The margin does not widen and the job count does not grow.

**Completed on 2026-12-21, before any digest.** Writing and reviewing the scripts raised cases the text above leaves open:

- **Size.** Source tokens are characters divided by 2.5, [Anthropic's ratio for these models](https://platform.claude.com/docs/en/models/haiku-5-5/overview). A source over 800,000 tokens does not fit beside its digest and is not a job.
- **Length.** Both models are told that the reader sees the first 1,500 words. Longer digests are cut there, since extra length would buy recall.
- **A session that ends without a digest** is run again, up to three in all, however often the job is resumed. Its cost is added to that digest's. An unknown cost on either side makes Haiku count as infinitely dearer for that job. After three, Haiku's digest scores 0. Opus's stops the job, which stays unfinished, because a 0 for the reference would favour Haiku. A session that Claude Code itself breaks off, with no outcome from the model, is run again without counting. Reruns are reported.
- **A tagged fact** that a finished Haiku digest lost also fails the lever when the job itself never finishes.
- **A job number** is used once. A job that is deleted or stays unfinished is not replaced, so fewer than 12 jobs finish and the result is inconclusive.
- **Known bias.** Opus writes the questions, answers them and marks them. That may favour Opus's digests, so it works against the lever, not for it. Questions on single facts may be easy for both models, which would hide a difference.
- **By hand.** The pace guard, the job labels and the daily checks are kept in a dated private log. Test 2's table is computed from that log and the priced jobs.

## Test 2: usage per finished job

This part is descriptive and decides nothing by itself. Jobs were not assigned at random, they differ between accounts, the dates fall in the first weeks of a semester, and the earlier period ran on Opus 5.5 at the end of one while the new period runs on Opus 5.6. Differences may come from any of these, so the reporting borrows from the [TREND statement](https://www.cdc.gov/hivpartners/php/trend-statement/index.html), written for public-health evaluations.

- **Unit:** one finished fleet job, with its subagents. Results are per job, never per day.
- **Cost:** tokens in the job's transcripts, each message counted once, at [Anthropic's list prices](https://platform.claude.com/docs/en/about-claude/pricing) of 2026-12-21 for the model that produced it.
- **Reported for each arm and period:** the number of jobs, the median and range of cost, tokens by type, review rounds, blocking findings, and fixes needed after merge.
- **The pace guard:** how many jobs it held and for how long, days spent at a limit, and the allowance left at each reset. An allowance that expires unused counts against the guard.
- **Overhead:** Test 1's extra sessions and the orchestrator's own usage are listed separately, not inside a job's cost.

## Checks and stop rule

Each job is labelled excluded or in the trial before it starts, and each earlier-period job before its cost is computed; labels never change. A daily pass, at a fixed hour, reads both usage meters and:

1. lists the new labels;
2. reads the model recorded in each excluded job's transcript;
3. lists each collaborator request with the times it was asked and answered;
4. logs each correction a collaborator makes to our work.

The trial pauses the same day if an excluded job used any model but Opus, if an error reached a collaborator, or if pacing delayed a collaborator's request. It also pauses if a Haiku digest led to a wrong action in a risk class. A clean log is weak evidence; the exclusion is the protection. The trial resumes only after a dated `DEVIATIONS.md` entry names the cause and fix, but no collaborator or project.

## What follows from the result

- **Haiku reading** joins budget mode only if it is non-inferior, breaks no zero-regression rule, and is cheaper. Otherwise it stays off.
- **The pace guard** is offered as an option, with its measured holds and unused allowance shown. No claim is made that it saves usage.
- **The plan-size decision** uses Test 2's per-job costs and days at a limit.

All scripts, prompts, model IDs and effort levels are committed before the first digest is written. Sources, keys, digests and collaborator logs stay private; only scores, counts and costs are published.
