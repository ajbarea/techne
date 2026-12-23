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
- Not used: the environment, a temp file or an encoding. The guard's README lists them as holes in
  its rule.
- Tests in `plugins/phylax/tests/register.test.ts` and `tests/test_git_guards.py`; three mutants of
  the fix each failed a test.
- Checked in a headless 2.1.354 session: the old plugin refused a read and a commit; the new one ran
  the read and refused the commit for its attribution line.

## Next

- Independent review (guard code: until a round is clean), then the pull request.

## Verify

`make lint plugin-validate plugin-test test test-hooks-oldest build`.
