<!-- budget: 1100 words -->
# Budget mode, step 1: pre-registration

Registered 2026-12-21, before any run it covers. Nothing here changes after the first digest is scored. A deviation goes in `quality/DEVIATIONS.md`, dated, with its reason.

This is a separate study from [PREREGISTRATION.md](PREREGISTRATION.md), which tests Sonnet as the author and stays as registered. In step 1, Opus still orchestrates, writes and reviews everything. Only two levers that should cut usage are switched on.

## Question

Do the two levers save usage on real work without losing information the work needs?

1. **Haiku for bulk reading.** A Haiku subagent reads long, read-only material (logs, many files, long web pages) and returns a digest. Anthropic's cost guide suggests Haiku for simple subagent tasks ([Claude Code docs](https://code.claude.com/docs/en/costs)). We found no published test of Haiku against Opus at this job, so the study includes one.
2. **A pace guard.** By the end of day *n* of the usage week, the account has used at most 14 × *n* percent of its weekly allowance. Above that line, no new job starts until the line catches up. A running job is never stopped.

The 1-hour prompt cache for subagents has been on for both accounts since October, so this study cannot measure it.

## Period and arms

- **Budget arm:** one subscription account, from Mon 2026-12-21 13:00 to Mon 2027-01-04 13:00 (US Eastern). These are two whole usage weeks, so each weekday counts twice.
- **Normal arm:** a second account over the same dates, with neither lever. Its allowance is spent until Wed 2026-12-23 13:00, so it starts then.
- **Earlier period:** the budget account's own finished jobs from 2026-12-07 13:00 to 2026-12-21 13:00.

## What is excluded

- **Shared research work.** Anything a research collaborator will read, run or merge stays on normal mode on both accounts, is never paced, and is left out of every number. No trial run uses the shared cluster or a team repository.
- **Risk classes.** Security, destructive-operation and governance material is never given to Haiku. Those classes stay on normal mode whatever the result.

## Test 1: does a Haiku digest keep what an Opus digest keeps?

**Task set.** The first 12 bulk-reading jobs on the budget account that are read-only, not excluded above, and at least 20,000 tokens of source. They are taken in order, with no selection by topic or result.

**Procedure, for each job:**

1. The source is saved to a file, so both models read the same bytes.
2. A fresh Opus session, which sees the source and the job's request but no digest, writes 20 questions the request needs answered. Each answer quotes its line in the source. A script checks that every quote is in the source; a question whose quote is not there is replaced before any digest is scored.
3. Haiku 5.5 and Opus 5.5 each write a digest from the same prompt, 3 times, in fresh sessions. Neither sees the questions.
4. A fresh Opus grader answers the 20 questions from one digest at a time, without knowing which model wrote it. An answer is correct when it states the fact in the key.

**Measure.** A digest's score is its share of correct answers. For job *t*, *d_t* is Haiku's mean score minus Opus's.

**Decision.** Haiku digests are non-inferior when the one-sided 95% lower bound on the mean of *d_t* is above −0.05. As in the main registration, both a job-level percentile bootstrap (10,000 resamples, seed 20261221) and a t interval must clear the margin.

**Zero-regression rule.** If a digest omits or misstates a security, destructive-operation or governance fact that is in the key, the lever fails, whatever the mean says.

**Cost.** For each job, the ratio is Haiku's median digest cost over Opus's. The lever is cheaper when the one-sided 95% upper bound on the median ratio (same bootstrap) is below 1.

**Power.** With 12 jobs, 80% power at a true difference of 0 needs a standard deviation of *d_t* of at most 0.069. If the data are noisier, or fewer than 12 jobs arrive, the result is **inconclusive** and Opus keeps the reading. The margin does not widen and the job count does not grow.

## Test 2: usage per finished job

This part is descriptive and decides nothing by itself. Jobs were not assigned at random, they differ between accounts, and the dates fall over a holiday. Differences may come from any of these, which is why the reporting follows the [TREND statement](https://www.cdc.gov/hivpartners/php/trend-statement/index.html) for non-randomized comparisons.

- **Unit:** one finished fleet job, with its subagents. Results are per job, never per day.
- **Cost:** tokens in the job's transcripts, each message counted once, at [Anthropic's list prices](https://platform.claude.com/docs/en/about-claude/pricing) of 2026-12-21 for the model that produced it.
- **Reported for each arm and period:** the number of jobs, the median and range of cost, tokens by type, review rounds, blocking findings, and fixes needed after merge.
- **The pace guard:** how many jobs it held and for how long, days spent at a limit, and the allowance left at each reset. An allowance that expires unused counts against the guard.
- **Overhead:** Test 1's extra sessions and the orchestrator's own usage are listed separately, not inside a job's cost.

## Checks and stop rule

Both accounts' usage meters are read daily at the same hour. The same daily pass:

1. labels each new job excluded or in the trial, at launch;
2. reads the model recorded in each excluded job's transcript;
3. lists each collaborator request with the times it was asked and answered;
4. logs each correction a collaborator makes to our work.

The trial pauses the same day if an excluded job used any model but Opus, if an error reached a collaborator, or if pacing delayed a collaborator's request. It also pauses if a Haiku digest led to a wrong action in a risk class. Few collaborator requests fall in the holidays, so a clean log is weak evidence; the exclusion is the protection.

## What follows from the result

- **Haiku reading** joins budget mode only if it is non-inferior, breaks no zero-regression rule, and is cheaper. Otherwise it stays off.
- **The pace guard** is offered as an option, with its measured holds and unused allowance shown. No claim is made that it saves usage.
- **The plan-size decision** uses Test 2's per-job costs and days at a limit, with the limits above stated beside them.

The scripts that build the keys, score the digests and price the jobs are committed before the first digest is scored.
