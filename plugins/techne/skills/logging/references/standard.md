<!-- budget: 1800 words -->
# Logging standard

What a repo's logs must do so that a bug can be found from the logs alone, on a laptop and in a
CI run. `scripts/logcheck.py` checks what a program can check; a reviewer reads for the rest.

`# research(2026-10)`, refreshed `# research(2026-12)` (2026-12-01 and 2026-12-23).

`sisters` runs the same script (check 16), so a rule cannot drift between them.

Code-level rules belong to each stack's linter, which already runs in `make lint` and CI. The
script checks that those rules are on and covers what no linter checks, such as a secret in a log
call, a log file without a cap, or a program that sets up no logging.

## Every stack

- **Two audiences, two outputs.** A CLI prints its results to stdout for the user. Diagnostics go
  to stderr, or to a log file, never mixed into stdout.
- **Structured in files, readable on a terminal.** A log file holds one JSON object per line, so
  a script or an agent can filter it. A terminal shows the same events as plain lines.
- **Every event says when, where, who and what** (OWASP): a UTC timestamp, the logger or module,
  the run or session id, the event and its outcome. A message names the value that was wrong and
  what was expected, not only that something failed.
- **Each event has a stable name** beside the message, so filters outlive wording
  (OpenTelemetry's `EventName`): lowercase, dotted namespace, snake_case words
  (`fleet.delegate.refused`), never a value. `EventName` is in the Stable log model;
  the event conventions are still in Development. A plain log call has `event: null`. Fields take
  semantic convention names where one exists (`code.function.name`). `# research(2026-12)`
- **Every line names the program and the start.** `service`, `version` and `run_id`, new at each
  start (OWASP: application name and version; OpenTelemetry: `service.name`, `service.version`,
  `service.instance.id`, all Stable). The fields, their order and types are in
  [`log_schema.json`](../templates/shared/log_schema.json), and
  [`log_samples.jsonl`](../templates/shared/log_samples.jsonl) tests a writer in any language.
  `# research(2026-12)`
- **Start, stop and crash are lines** (OWASP lists start-ups and shut-downs). A start line, a line
  at normal exit, and one for an uncaught exception, in a thread too. A log with neither was
  killed, left through `os._exit` or `exec`, or still runs. A `multiprocessing` worker logs its own
  end: no hook sees it crash. `# research(2026-12)`
- **A unit of work ends in one summary line**: `outcome`, `duration_ms` as a number, and the counts
  that explain it. Common; no measured benefit found. `# research(2026-12)`
- **A refusal names what it compared.** A guard or check that refuses logs, at warning, both
  values it compared and the test that failed:
  `event=fleet.pane.claim_refused pane=%1 owner=%7 test=pane_owner_matches`, with the same field
  names in every process the request crosses. OWASP lists authorization and validation failures
  as events to log; warning, since a refusal is the guard working. A secret, or a digest
  or signature made from one, is named and never shown: log its name and whether it matched.
  → `refusal-without-inputs`; same names across processes is a review item.
  `# research(2026-12)`
- **Levels:**

  | Level | Belongs here | Example |
  |---|---|---|
  | DEBUG | Detail for diagnosing one problem; off by default | the request sent, the branch taken |
  | INFO | The program doing what it should, once per unit of work | "synced 12 repos in 4.1 s" |
  | WARNING | Unexpected, but the work continues | a retry, a fallback, a deprecated key |
  | ERROR | One piece of work failed; the program goes on | a repo that could not be read |
  | CRITICAL | The program cannot continue | the config does not parse |

  An exception is logged once, where it is handled, as `exception.type`, `exception.message` and
  `exception.stacktrace` (OpenTelemetry, Stable); a function that re-raises does not log it. To cut
  volume, drop DEBUG, never WARNING or above (OpenTelemetry severity: INFO 9, WARN 13). `# research(2026-12)`
- **Never log a secret.** Passwords, tokens, API keys, session tokens, connection strings,
  keys and cookies are removed, masked or hashed before they reach a log call (OWASP; CWE-532).
  A run or Claude Code session id is a correlation id, not a credential, and is logged. Log a
  length, a fingerprint or `set`/`unset` instead. Personal data (names, email addresses, file
  paths under a home folder) is logged only when the event needs it. User input is length-capped
  and has CR and LF escaped, which a JSON encoder does.
- **One id across processes.** A run that spans processes (a hook, a CLI, a backend) carries one
  id in every line. When OpenTelemetry is in use, that is the W3C `traceparent` trace id, passed
  to a child process in the `TRACEPARENT` environment variable (OpenTelemetry's environment
  carrier spec, Stable), and each line carries `trace_id` and `span_id` in hex; an exception
  is a log record, since span events are deprecated. Without it, the entry point passes its
  `run_id` in an environment variable named after the repo (`KLEPSYDRA_RUN_ID`), and a child
  that gets one logs it as its own `run_id`. A Claude Code hook logs its input's `session_id`.
- **A unit of work is one trace.** A job, a worker or a delegated call starts a new trace; a job
  or a delegate names the trace that started it as `parent_trace`, and a worker's launch line
  names the worker's trace. Each process under it logs its own `span_id` and its parent's
  (`parent_span_id`), so a merged timeline shows what started what; a process that starts no
  span of its own (a hook) logs the span it runs under as `span_id`.
  A query for a PR or a commit joins by their own ids, not by trace.
  A long-lived parent (a tmux server, a service manager) copies the environment of whatever starts it into every later child, so the launcher drops
  `TRACEPARENT` before it, or every child shares one trace. A tool that runs on a session's
  behalf logs that session as `caller_session`; `session_id` stays the session the line is
  about. An agent harness may ignore an incoming `TRACEPARENT` for its own spans (interactive
  Claude Code by design; headless `-p` since 2.1.257, claude-code#99607), so a job also passes
  its id in its own variable. OpenTelemetry's GenAI names
  (`gen_ai.conversation.id`, `execute_tool`) are still in Development; use them when exporting,
  not as log field names. `# research(2026-12)`
- **Files have a cap.** A log file rotates by size or by time and keeps a fixed number of old
  files.
- **One file, several writers.** A line is one write under `O_APPEND`: POSIX puts nothing between
  finding the end and writing. NFS and Windows promise no such thing, and both NTFS and a Windows
  drive in WSL lost lines when measured, so there every write takes a lock. `# research(2026-12)`
- **Logs never enter git.** `*.log` and the log folder are in `.gitignore`.

## Where log files go

| OS | User log folder | Python (`platformdirs.user_log_dir`) |
|---|---|---|
| Linux, WSL | `$XDG_STATE_HOME/<app>/log`, default `~/.local/state/<app>/log` | same |
| macOS | `~/Library/Logs/<app>` | same |
| Windows | `%LOCALAPPDATA%\<app>\Logs` | `%LOCALAPPDATA%\<author>\<app>\Logs` |

The XDG spec names logs as state data. On WSL, a Linux program writes to the Linux file system,
not the slower mounted Windows drive. A Tauri app's
`LogDir` target uses `%LOCALAPPDATA%\<bundle id>\logs` on Windows, `~/.local/share/<bundle
id>/logs` on Linux and `~/Library/Logs/<bundle id>` on macOS. A repo's own development runs
write to `logs/` in the repo (the dev-runner convention), ignored by git and pruned after 30
days by `make clean`.

## Python

- **The shared logger**, [`applog.py`](../templates/shared/applog.py), does this for one process on
  stdlib `logging`; the program hands ids on (`setup(run_id=...)`, `TRACEPARENT`).
  It masks values under a secret's name, and searches a string or bytes field only when it
  starts as JSON does. A token of a published form (Anthropic, GitHub, AWS, Slack) is masked in
  any text.
  `scripts/sync_logger.py --add <path> <repo>` places a copy, and `--check` fails when one drifts.
  A program that logs, starts processes or uses the network sets logging up at its entry point.
  → `no-log-setup`.
- **structlog when a service needs bound context** (a request id carried into every line). structlog 26.1
  recommends JSON in production and pretty output when stderr is a terminal.
- `logger = logging.getLogger(__name__)` in every module. A library adds only a `NullHandler`
  and never logs to the root logger; the application configures handlers once.
- Pass values as arguments, `logger.info("synced %d repos", n)`, so formatting is deferred and
  a structured handler keeps the fields apart. Use `logger.exception` inside `except`.
- ruff selects `G` and `LOG`: they reject f-strings and `.format` in log calls (G001 to G004),
  `warn` (G010), root-logger calls (LOG015), `exception` outside a handler (LOG004) or
  with `exc_info=False` (LOG007), and `exc_info=True` outside a handler (LOG014, ruff 0.12).
  → `lint-python`.
- A file handler is `RotatingFileHandler(maxBytes=..., backupCount=...)`, with both set: if
  either is 0, it never rotates. `TimedRotatingFileHandler` needs `backupCount`. A plain
  `FileHandler` or `basicConfig(filename=...)` grows without a cap. `WatchedFileHandler` is
  for a file that `logrotate` rotates. → `unbounded-log-file`.
- A slow handler (network, email) sits behind `QueueHandler` and `QueueListener`.
- OpenTelemetry export uses `opentelemetry-instrumentation-logging`'s handler; the SDK's
  `LoggingHandler` is deprecated (1.40) and the Events API removed (1.44). `# research(2026-12)`
- A script without a logger prints a refusal or warning with `print(..., file=sys.stderr)`. A
  `print()` to stdout in the run of prints right before `return 1`, `sys.exit(1)` or
  `raise SystemExit(1)` is the failure's message on the wrong stream. A checker's findings
  are its result and stay on stdout, with a `logcheck: ignore` saying so.
  → `stderr-for-errors`.

## Rust

- `tracing` with `tracing-subscriber` (0.3.23): an `EnvFilter` read from `RUST_LOG`, a
  plain-text layer on stderr and a JSON layer for the file.
- Files through `tracing-appender` (0.2.6): `RollingFileAppender::builder()` with
  `.max_log_files(n)` and a rotation other than `Rotation::NEVER`. The `rolling::daily()` style
  constructors keep every file, and there is no size-based rotation (tracing#1940). Keep the
  non-blocking writer's guard alive until exit, or the last lines are lost. → `unbounded-log-file`.
- OpenTelemetry export is the `opentelemetry-appender-tracing` layer (0.33, Stable).
  `# research(2026-12)`
- A Tauri app may use `tauri-plugin-log` (2.10.2, built on the `log` crate) instead; then set
  `max_file_size` and `RotationStrategy::KeepSome(n)`, since `KeepAll` keeps every file.
  `tracing` events reach it only through a bridge.
- Under `[lints.clippy]`, `print_stdout`, `print_stderr` and `dbg_macro` are `warn`, so a stray
  `eprintln!` fails lint; a CLI's usage text takes an `#[allow]` where it prints. Set
  `allow-print-in-tests` and `allow-dbg-in-tests` in `clippy.toml`. → `lint-rust`.

## TypeScript and JavaScript

- Raw `console.log`, `console.info` and `console.debug` do not ship to a browser (ESLint
  `no-console`). Turn on `no-console` with `allow: ["warn", "error"]`, or Biome's
  `noConsole` (off by default). → `lint-js`.
- The app logs through one small level-gated module: debug lines appear in development and are
  dropped from production builds; `warn` and `error` stay. A Node service uses pino, whose
  `redact` paths do not work in a browser, so browser code removes secrets before the call.
- A Tauri front end sends its lines to the backend log with `@tauri-apps/plugin-log`, so one
  file holds both sides.

## Shell

- Error and warning text goes to stderr, `echo "error: ..." >&2`, through one `err()` helper
  (Google's shell style guide). The check reads text that starts `error:`, `FAIL:` or the like,
  and any `echo` or `printf` right before `exit N` with N non-zero, on the same line or the
  next. → `stderr-for-errors`.
- A script that runs in CI prints its own errors as annotations (below).
- A secret is never echoed. Shell secrets are environment variables, named in capitals; the
  check reads only those. Piping one to a command (`printf '%s' "$TOKEN" | gh auth login
  --with-token`) or writing it to `$GITHUB_ENV` is fine. → `secret-in-log`.
- `set -x` is off in any script that handles a secret.

## GitHub Actions

- **Annotations name the cause.** A step reports a failure with
  `::error file=<path>,line=<n>,title=<short>::<message>`, shown on the run summary and the PR's
  changed lines: `logcheck.py --format github`, and ruff through `RUFF_OUTPUT_FORMAT: github` in
  the workflow's `env:`, so each step stays the command `make lint` runs locally.
  → in a workflow, `stderr-for-errors` asks for `::error::`.
- **Groups keep the log readable.** Wrap long output in `::group::<title>` and `::endgroup::`.
- **Masking.** `::add-mask::<value>` before a value derived from a secret is printed; each value
  is masked once per job. Never `echo` a secret, masked or not. → `secret-in-log`.
- **Debug on demand.** Extra detail goes to `::debug::`, shown only when the
  `ACTIONS_STEP_DEBUG` secret is `true` or on a debug re-run.
- **Logs outlive the runner.** A job that writes a log file uploads it with
  `actions/upload-artifact` (v7) under `if: failure()` (or `always()`), with a
  `retention-days` short enough for the repo's storage. Logs, artifacts, checks and runs are
  kept 90 days by default.
  → `ci-logs-not-uploaded`. `# research(2026-12)`
- **Step summaries** (`$GITHUB_STEP_SUMMARY`) hold a short table of results (1 MiB a step).
- **Skips are visible.** pytest runs with `-ra`, so each skip reason is in the log beside the
  failures; `-rs` alone drops the FAILED lines from the short summary.

## Sources

- OWASP Logging Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html
- Python logging HOWTO (3.15): https://docs.python.org/3/howto/logging.html
- Python logging handlers: https://docs.python.org/3/library/logging.handlers.html
- structlog 26.1.0, logging best practices: https://www.structlog.org/en/stable/logging-best-practices.html
- ruff rules, flake8-logging and flake8-logging-format: https://docs.astral.sh/ruff/rules/
- ruff CLI, `RUFF_OUTPUT_FORMAT`: https://docs.astral.sh/ruff/configuration/#full-command-line-interface
- pytest output, `-r` summary characters: https://docs.pytest.org/en/stable/how-to/output.html
- platformdirs platform paths: https://platformdirs.readthedocs.io/en/latest/platforms.html
- XDG Base Directory spec 0.8: https://specifications.freedesktop.org/basedir/latest/
- Microsoft, WSL file systems: https://learn.microsoft.com/en-us/windows/wsl/filesystems
- tracing-appender 0.2.6 Builder: https://docs.rs/tracing-appender/latest/tracing_appender/rolling/struct.Builder.html
- tracing-subscriber 0.3.23 EnvFilter: https://docs.rs/tracing-subscriber/latest/tracing_subscriber/filter/struct.EnvFilter.html
- Tauri logging plugin: https://v2.tauri.app/plugin/logging/
- tauri-plugin-log 2.10.1 RotationStrategy: https://docs.rs/tauri-plugin-log/latest/tauri_plugin_log/enum.RotationStrategy.html
- Cargo `[lints]`: https://doc.rust-lang.org/cargo/reference/manifest.html#the-lints-section
- ESLint no-console: https://eslint.org/docs/rules/no-console
- Biome noConsole: https://biomejs.dev/linter/rules/no-console/
- pino redaction (10.3.1): https://cdn.jsdelivr.net/npm/pino@10.3.1/docs/redaction.md
- Google shell style guide: https://google.github.io/styleguide/shellguide.html
- GitHub workflow commands: https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands
- actions/upload-artifact: https://github.com/actions/upload-artifact
- GitHub artifact and log retention: https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization
- W3C Trace Context: https://www.w3.org/TR/trace-context/
- OpenTelemetry environment variables as context carriers: https://opentelemetry.io/docs/specs/otel/context/env-carriers/
- OpenTelemetry log data model (spec 1.63.0): https://opentelemetry.io/docs/specs/otel/logs/data-model/
- Semantic conventions 1.45, code attributes: https://opentelemetry.io/docs/specs/semconv/registry/attributes/code/
- OpenTelemetry, deprecating span events (2026): https://opentelemetry.io/blog/2026/deprecating-span-events/
- opentelemetry-python changelog (1.40, 1.44): https://github.com/open-telemetry/opentelemetry-python/blob/main/CHANGELOG.md
- opentelemetry-rust: https://github.com/open-telemetry/opentelemetry-rust
- What's new in Python 3.14, logging: https://docs.python.org/3.14/whatsnew/3.14.html
- ruff rule codes (LOG014): https://github.com/astral-sh/ruff/blob/main/crates/ruff_linter/src/codes.rs
- tracing-appender changelog: https://github.com/tokio-rs/tracing/blob/main/tracing-appender/CHANGELOG.md
- tracing size-based rotation, tokio-rs/tracing#1940: https://github.com/tokio-rs/tracing/issues/1940
- GitHub, retention covers checks, runs and statuses (2026-10-01): https://github.blog/changelog/2026-10-01-actions-retention-now-covers-checks-runs-and-statuses/
- OpenTelemetry service attributes: https://opentelemetry.io/docs/specs/semconv/resource/service/
- OpenTelemetry exceptions in logs: https://opentelemetry.io/docs/specs/semconv/exceptions/exceptions-logs/
- OpenTelemetry events (Development): https://opentelemetry.io/docs/specs/semconv/general/events/
- POSIX `write`, `O_APPEND`: https://pubs.opengroup.org/onlinepubs/9799919799/functions/write.html
- Linux `open(2)`, `O_APPEND` on NFS: https://man7.org/linux/man-pages/man2/open.2.html
- Python logging cookbook, several processes: https://docs.python.org/3/howto/logging-cookbook.html
- OpenTelemetry attribute and event naming: https://opentelemetry.io/docs/specs/semconv/general/naming/
- OWASP Logging Vocabulary Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Logging_Vocabulary_Cheat_Sheet.html
- OpenTelemetry GenAI agent spans (Development): https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md
- Claude Code hooks reference (StopFailure, environment): https://code.claude.com/docs/en/hooks
- Headless Claude Code ignores an inbound TRACEPARENT, anthropics/claude-code#99607 (open): https://github.com/anthropics/claude-code/issues/99607
- Collector severity filtering (vendor guide, 2026-02): https://oneuptime.com/blog/post/2026-02-06-log-level-filtering-drop-debug-production-opentelemetry-collector/view
