# phylax: commands that name a Claude Code settings file

Branch `fix/phylax-settings-path`. phylax refused every `git` or `gh` command whose text names a
Claude Code settings file, even a read, with "the git guard failed".

## Cause

Claude Code's built-in guard `sec-default` refuses an installed mod's `$.process.run` whose argv or
stdin names a settings file ([source](https://github.com/anthropics/claude-code/tree/main/mods/sec-default),
`hooks/early-run/names-settings-file.ts`). `register.ts` puts the command in stdin.

## Done

- On that one refusal `register.ts` passes the call on without its stamp, so the `hooks.json`
  PreToolUse hook, which Claude Code feeds itself, runs the same `git_guards.py` on it.
- It steps aside only while the settings let that hook run. With `disableAllHooks` or
  `allowManagedHooksOnly` on, or the settings unreadable, a blocking guard refuses the command and
  says why; with only the warning on, the command runs and the gap is logged.
- Not used: the environment, a temp file or an encoding. The guard's README lists them as holes in
  its rule.
- Tests in `plugins/phylax/tests/register.test.ts` and `tests/test_git_guards.py`; twelve mutants
  of the fix each failed a test.
- Checked in a headless 2.1.354 session: the old plugin refused a read and a commit; the new one ran
  the read and refused the commit for its attribution line.
- Review r1 (on 5afa029f): 1 Blocking (`disableAllHooks` written mid-session stops the hook, not the
  module, so an attribution commit passed), 1 Nit (a loosened match passed the tests); both fixed.
- Review r2 (on 8f214351): nothing Blocking; 1 Should-fix (the tests passed a read of one settings
  source), 2 Nits (the log line, the way out); all fixed.
- Live, 2.1.354, written mid-session: `disableAllHooks` is refused now. `enabledPlugins: false` and a
  project's `allowManagedHooksOnly` do not stop the hook.
- Known: `allowManagedHooksOnly` from real managed settings is untested. An organization's mod that
  drops only phylax's hooks does not show in settings. A setting that changes between the read and
  the hook is missed. With `disableAllHooks` on, subagents'
  commands and the shape guards go unchecked, as before this branch.

## Next

- Independent review (guard code: until a round is clean), then the pull request.

## Verify

`make lint plugin-validate plugin-test test test-hooks-oldest build`.
