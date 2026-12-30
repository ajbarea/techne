import { describe, expect, test } from 'claude-code/testing'
import type { On, ProcessRunInit, ProcessRunResult } from 'claude-code'
import { hookStopped } from '../hooks/register'

const ATTRIBUTION = { block_attribution_trailers: true }
const COMMITS_MD = { block_commits_md: true }
const WARN_ONLY = { warn_main_checkout_commit: true }
const CWD = '/work/repo'
const SESSION = '0b8f5a2c-6d1e-4f3a-9c7b-2e4d6f8a1b3c'

const DENY = JSON.stringify({
  hookSpecificOutput: {
    hookEventName: 'PreToolUse',
    permissionDecision: 'deny',
    permissionDecisionReason: 'phylax: this commit message carries an attribution line.',
  },
})
const WARNING = JSON.stringify({
  systemMessage: 'phylax: committing in the main checkout',
  hookSpecificOutput: { hookEventName: 'PreToolUse', additionalContext: 'phylax: committing in the main checkout' },
})

// What Claude Code's built-in guard (sec-default) answers a mod's $.process.run whose argv or stdin
// names a settings file: https://github.com/anthropics/claude-code/tree/main/mods/sec-default
const HOST_REFUSAL = 'a Claude Code settings file is not for plugins outside policy to write; read settings with $.settings.read'
const NAMES_SETTINGS = /\.claude\/settings(\.local)?\.json/i

type Guard = Partial<ProcessRunResult> | Error

// Stands in for the engine: the session's directory, python3 running git_guards.py, and Bash.
// `held` makes the engine hold the stamp's write, as an organization's settings can.
// `settings` is what $.settings.read() resolves to, or the Error it rejects with. A read of one
// source gets {}, since only the merged settings say what Claude Code runs under.
function engine(on: On, guard: Guard, held?: string, sessionFails = false, settings: unknown = {}) {
  const runs: { argv: readonly string[]; init?: ProcessRunInit }[] = []
  const bash: string[] = []
  // Every write of the stamp, and what it held when Bash ran (where the fallback reads it).
  const stamps: (string | undefined)[] = []
  let stamp: string | undefined
  const stampAtRun: (string | undefined)[] = []
  const logs: string[] = []
  on('session.cwd', () => ({ value: CWD }))
  on('session.id', () => {
    if (sessionFails) throw new Error('no session id here')
    return { value: SESSION }
  })
  on('settings.read', ($, e) => {
    if (e.source !== undefined) return { value: {} }
    if (settings instanceof Error) return { deny: settings.message }
    return { value: settings as Record<string, unknown> }
  })
  on('ui.log', ($, e) => {
    logs.push(e.text)
    return { value: undefined }
  })
  on('env.set', ($, e) => {
    if (e.name === 'PHYLAX_GUARD_CHECKED') {
      stamps.push(e.value)
      if (held !== undefined) return { value: { deny: held } }
      stamp = e.value
    }
    return { value: {} }
  })
  on('process.run', ($, e) => {
    runs.push(e)
    if (NAMES_SETTINGS.test([...e.argv, e.init?.stdin ?? ''].join('\n'))) return { deny: HOST_REFUSAL }
    // A deny rejects the caller's $.process.run, as a python3 that cannot start does.
    if (guard instanceof Error) return { deny: guard.message }
    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false, ...guard } }
  })
  on('tool.call', { tool: 'Bash' }, ($, e) => {
    bash.push(e.command)
    stampAtRun.push(stamp)
    return { result: { stdout: 'ran', stderr: '', interrupted: false }, text: 'ran' }
  })
  return { runs, bash, stamps, stampAtRun, logs }
}

describe('attribution text', () => {
  test('commit and PR attribution are blanked at the source', { options: ATTRIBUTION }, async ($, on) => {
    on('attribution.text', ($, e) => ({ text: e.text }))
    expect((await $.attribution.text({ kind: 'commit', text: 'Co-Authored-By: Claude' })).text).toBe('')
    expect((await $.attribution.text({ kind: 'pr', text: 'Generated with Claude Code' })).text).toBe('')
    expect((await $.attribution.text({ kind: 'remedy', text: 'kept' })).text).toBe('kept')
  })

  test('the option off leaves attribution to the settings', { options: COMMITS_MD }, async ($, on) => {
    on('attribution.text', ($, e) => ({ text: e.text }))
    expect((await $.attribution.text({ kind: 'commit', text: 'trailer' })).text).toBe('trailer')
  })
})

describe('git guard', () => {
  test('a deny from the guard refuses the command', { options: ATTRIBUTION }, async ($, on) => {
    const { runs, bash } = engine(on, { stdout: DENY })
    const out = await $.tool.call({ tool: 'Bash', command: "git commit -m 'x'" })
    expect(out.deny).toContain('attribution line')
    expect(bash).toEqual([])
    expect(runs).toHaveLength(1)
  })

  test('the guard gets the command, the cwd and every option', { options: COMMITS_MD }, async ($, on) => {
    const { runs } = engine(on, {})
    await $.tool.call({ tool: 'Bash', command: 'git add .' })
    const { argv, init } = runs[0]!
    expect(argv[0]).toBe('python3')
    expect(argv[1]).toMatch(/hooks\/git_guards\.py$/)
    // python3 starts from the plugin (the script's folder's parent), never the session folder.
    expect(init?.cwd).toBe(argv[1]!.replace(/\/hooks\/git_guards\.py$/, ''))
    expect(init?.cwd).not.toBe(CWD)
    const { tool_use_id: callId, ...stdin } = JSON.parse(init?.stdin ?? '{}')
    expect(typeof callId).toBe('string')
    expect(stdin).toEqual({
      hook_event_name: 'PreToolUse',
      session_id: SESSION,
      tool_name: 'Bash',
      tool_input: { command: 'git add .' },
      cwd: CWD,
    })
    expect(init?.env).toEqual({
      CLAUDE_PLUGIN_OPTION_BLOCK_ATTRIBUTION_TRAILERS: 'false',
      CLAUDE_PLUGIN_OPTION_BLOCK_COMMITS_MD: 'true',
      CLAUDE_PLUGIN_OPTION_WARN_MAIN_CHECKOUT_COMMIT: 'false',
      CLAUDE_PLUGIN_OPTION_BLOCK_SECRETS: 'false',
      CLAUDE_PLUGIN_OPTION_BLOCK_LONG_BODIES: 'false',
      CLAUDE_PLUGIN_OPTION_BLOCK_SKIPPED_HOOKS: 'false',
      CLAUDE_PLUGIN_OPTION_BLOCK_PIPED_GATE: 'false',
    })
  })

  test('the guard gets the call id, and runs without a session id it cannot read', { options: COMMITS_MD }, async ($, on) => {
    const { runs } = engine(on, {}, undefined, true)
    const out = await $.tool.call({ tool: 'Bash', command: 'git add .', tool_use_id: 'toolu_7' })
    expect(out.deny).toBeUndefined()
    const stdin = JSON.parse(runs[0]!.init?.stdin ?? '{}')
    expect(stdin.tool_use_id).toBe('toolu_7')
    expect('session_id' in stdin).toBe(false)
  })

  test('a command with no git or gh never starts python3', { options: ATTRIBUTION }, async ($, on) => {
    const { runs, bash } = engine(on, { stdout: DENY })
    const out = await $.tool.call({ tool: 'Bash', command: 'ls -la' })
    expect(out.deny).toBeUndefined()
    expect(runs).toEqual([])
    expect(bash).toEqual(['ls -la'])
  })

  test('a clean verdict lets the command run', { options: ATTRIBUTION }, async ($, on) => {
    const { bash } = engine(on, {})
    const out = await $.tool.call({ tool: 'Bash', command: 'time git status' })
    expect(out.deny).toBeUndefined()
    expect(bash).toEqual(['time git status'])
  })

  test('a warning runs the command and reaches the model', { options: WARN_ONLY }, async ($, on) => {
    const { bash } = engine(on, { stdout: WARNING })
    const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })
    expect(bash).toEqual(['git commit -m x'])
    expect(out.context).toEqual(['phylax: committing in the main checkout'])
  })

  test('a guard that fails refuses while a blocking guard is on', { options: COMMITS_MD }, async ($, on) => {
    const { bash } = engine(on, { exitCode: 1, stderr: 'phylax git guard error: boom' })
    const out = await $.tool.call({ tool: 'Bash', command: 'git add .' })
    expect(out.deny).toContain('phylax git guard error: boom')
    expect(bash).toEqual([])
  })

  test('a guard that cannot start refuses while a blocking guard is on', { options: ATTRIBUTION }, async ($, on) => {
    const { bash } = engine(on, new Error('spawn python3 ENOENT'))
    const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })
    expect(out.deny).toContain('spawn python3 ENOENT')
    expect(bash).toEqual([])
  })

  test('a failed guard lets the command run when only the warning is on', { options: WARN_ONLY }, async ($, on) => {
    const { bash } = engine(on, { exitCode: 1, stderr: 'boom' })
    const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })
    expect(out.deny).toBeUndefined()
    expect(bash).toEqual(['git commit -m x'])
  })

  test('with every guard off nothing is checked', async ($, on) => {
    const { runs, bash } = engine(on, { stdout: DENY })
    const out = await $.tool.call({ tool: 'Bash', command: "git commit -m 'x'" })
    expect(out.deny).toBeUndefined()
    expect(runs).toEqual([])
    expect(bash).toEqual(["git commit -m 'x'"])
  })

  test('a passed call is named for the fallback while it runs, then cleared', { options: ATTRIBUTION }, async ($, on) => {
    const { stamps, stampAtRun, bash } = engine(on, {})
    await $.tool.call({ tool: 'Bash', command: 'git status', tool_use_id: 'toolu_1' })
    expect(bash).toEqual(['git status'])
    expect(stampAtRun).toEqual(['toolu_1'])
    expect(stamps).toEqual(['toolu_1', undefined])
  })

  test('a held stamp is logged and the command still runs', { options: ATTRIBUTION }, async ($, on) => {
    const { bash, stampAtRun, logs } = engine(on, {}, 'held by policy')
    await $.tool.call({ tool: 'Bash', command: 'git status', tool_use_id: 'toolu_3' })
    expect(bash).toEqual(['git status'])
    expect(stampAtRun).toEqual([undefined])
    expect(logs.some(line => line.includes('held by policy'))).toBe(true)
  })

  test('a refused call names nothing', { options: ATTRIBUTION }, async ($, on) => {
    const { stamps } = engine(on, { stdout: DENY })
    await $.tool.call({ tool: 'Bash', command: "git commit -m 'x'", tool_use_id: 'toolu_2' })
    expect(stamps).toEqual([])
  })

  test("a subagent's call is left to the guards.json fallback", { options: ATTRIBUTION }, async ($, on) => {
    const { runs, stamps, bash } = engine(on, { stdout: DENY })
    // The engine stamps agentId on a subagent's call; the test stands in for it.
    const subagentCall = { tool: 'Bash', command: "git commit -m 'x'", agentId: 'agent-7' }
    const out = await $.tool.call(subagentCall as Parameters<typeof $.tool.call>[0])
    expect(out.deny).toBeUndefined()
    expect(runs).toEqual([])
    expect(stamps).toEqual([])
    expect(bash).toEqual(["git commit -m 'x'"])
  })

  test('a failed check beside a warning still refuses', { options: { ...COMMITS_MD, ...WARN_ONLY } }, async ($, on) => {
    const { bash } = engine(on, { exitCode: 2, stdout: WARNING, stderr: 'phylax git guard error: x\nphylax: could not finish' })
    const out = await $.tool.call({ tool: 'Bash', command: 'git commit -m x' })
    expect(out.deny).toContain('phylax git guard error: x')
    expect(bash).toEqual([])
  })

  test('output the mod cannot read refuses while a blocking guard is on', { options: COMMITS_MD }, async ($, on) => {
    const { bash } = engine(on, { stdout: '{"hookSpecificOutput": ' })
    const out = await $.tool.call({ tool: 'Bash', command: 'git add .' })
    expect(out.deny).toContain('phylax: the git guard failed')
    expect(bash).toEqual([])
  })

  // Claude Code runs the guards.json PreToolUse hook beneath every mod's tool.call hook and hands
  // it the call itself; `answer` stands in for that hook's decision.
  function fallback(on: On, answer: { deny?: string } = {}) {
    const checked: string[] = []
    on('classic.PreToolUse', { tool: 'Bash' }, ($, e, next) => {
      checked.push(e.command)
      return answer.deny === undefined ? next(e) : { deny: answer.deny }
    })
    return checked
  }

  for (const command of ['git diff; grep -rn WORD ~/.claude/settings.json', 'cat .claude/settings.local.json && git status']) {
    test(`a command naming a settings file is checked by the guards.json hook: ${command}`, { options: ATTRIBUTION }, async ($, on) => {
      const checked = fallback(on)
      const { bash, stamps } = engine(on, {})
      const out = await $.tool.call({ tool: 'Bash', command, tool_use_id: 'toolu_8' })
      expect(out.deny).toBeUndefined()
      expect(bash).toEqual([command])
      // No stamp, so git_guards.py does not stand down for this call.
      expect(checked).toEqual([command])
      expect(stamps).toEqual([])
    })
  }

  test('the guards.json hook refuses a command naming a settings file', { options: ATTRIBUTION }, async ($, on) => {
    const checked = fallback(on, { deny: 'phylax: this commit message carries an attribution line.' })
    const { bash } = engine(on, {})
    const out = await $.tool.call({ tool: 'Bash', command: "git add .claude/settings.json && git commit -m 'x'" })
    expect(JSON.stringify(out)).toContain('attribution line')
    expect(checked).toHaveLength(1)
    expect(bash).toEqual([])
  })

  const READ = 'cat .claude/settings.json; git status'
  for (const settings of [{ disableAllHooks: false }, { allowManagedHooksOnly: false }, { permissions: {} }]) {
    test(`plugin hooks on (${JSON.stringify(settings)}): the guards.json hook gets the command`, { options: ATTRIBUTION }, async ($, on) => {
      const checked = fallback(on)
      const { bash } = engine(on, {}, undefined, false, settings)
      expect((await $.tool.call({ tool: 'Bash', command: READ })).deny).toBeUndefined()
      expect(checked).toEqual([READ])
      expect(bash).toEqual([READ])
    })
  }

  // A settings value Claude Code would drop as invalid still counts as on: the hook is not known to run.
  const stopped: [string, unknown, string, string][] = [
    ['disableAllHooks', { disableAllHooks: true }, 'the disableAllHooks setting is on', 'turn disableAllHooks off'],
    ['a disableAllHooks that is no Boolean', { disableAllHooks: 'true' }, 'the disableAllHooks setting is on', 'turn disableAllHooks off'],
    ['allowManagedHooksOnly', { allowManagedHooksOnly: true }, 'the allowManagedHooksOnly setting is on', 'ask their administrator'],
    ['a settings read that fails', new Error('no settings here'), 'no settings here', 'restart Claude Code'],
  ]
  for (const [name, settings, why, remedy] of stopped) {
    test(`${name}: a command naming a settings file is refused with the reason`, { options: ATTRIBUTION }, async ($, on) => {
      const checked = fallback(on)
      const { bash } = engine(on, {}, undefined, false, settings)
      const out = await $.tool.call({ tool: 'Bash', command: READ })
      expect(out.deny).toContain(why)
      expect(out.deny).toContain('without naming the settings file')
      expect(out.deny).toContain('git add -n')
      expect(out.deny).toContain(remedy)
      expect(checked).toEqual([])
      expect(bash).toEqual([])
    })

    test(`${name}: with only the warning on, the command runs and the gap is logged`, { options: WARN_ONLY }, async ($, on) => {
      const { bash, logs } = engine(on, {}, undefined, false, settings)
      expect((await $.tool.call({ tool: 'Bash', command: READ })).deny).toBeUndefined()
      expect(bash).toEqual([READ])
      expect(logs.some(line => line.includes(why) && line.includes('the main-checkout warning may not run'))).toBe(true)
    })
  }

  test('settings that are not an object count as unreadable', () => {
    for (const settings of [undefined, null, 'x', []]) expect(hookStopped(settings)?.why).toContain('could not be read')
    expect(hookStopped({})).toBeUndefined()
  })

  test('disableAllHooks leaves a command the mod can check to the mod', { options: ATTRIBUTION }, async ($, on) => {
    const { runs, bash } = engine(on, {}, undefined, false, { disableAllHooks: true })
    expect((await $.tool.call({ tool: 'Bash', command: 'git status' })).deny).toBeUndefined()
    expect(runs).toHaveLength(1)
    expect(bash).toEqual(['git status'])
  })

  for (const why of ['this repeats a call that was not allowed', 'the settings of this Claude Code sandbox refuse python3']) {
    test(`any other refusal of the guard process still refuses the command: ${why}`, { options: ATTRIBUTION }, async ($, on) => {
      const checked = fallback(on)
      const { bash } = engine(on, new Error(why))
      const out = await $.tool.call({ tool: 'Bash', command: 'git status' })
      expect(out.deny).toContain('phylax: the git guard failed')
      expect(checked).toEqual([])
      expect(bash).toEqual([])
    })
  }
})
