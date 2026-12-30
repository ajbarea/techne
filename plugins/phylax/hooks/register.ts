import type { PluginOptions, Register } from 'claude-code'

// The guard options, as the manifest's userConfig names them.
const GUARDS = ['block_attribution_trailers', 'block_commits_md', 'warn_main_checkout_commit', 'block_secrets', 'block_long_bodies', 'block_skipped_hooks', 'block_piped_gate'] as const
// The guards that refuse a command; warn_main_checkout_commit only warns.
const BLOCKING = ['block_attribution_trailers', 'block_commits_md', 'block_secrets', 'block_long_bodies', 'block_skipped_hooks', 'block_piped_gate'] as const
// git_guards.py looks no further at a command without one of these words.
const GIT_OR_GH = /\b(git|gh)\b/
// A commit makes a few git calls of 5 s each and one secret scan of 20 s inside git_checks.py.
const GUARD_TIMEOUT_MS = 55_000
// Claude Code's built-in guard refuses a mod's $.process.run whose argv or stdin names a Claude
// Code settings file, and its README lists the environment, a file and an encoding as holes in
// that rule, not as ways through: https://github.com/anthropics/claude-code/tree/main/mods/sec-default
const HOST_HOLDS_SETTINGS = 'a Claude Code settings file is not for plugins outside policy'
// The settings that stop a plugin's hooks.json hooks, and what the user can do about each. Written
// mid-session, disableAllHooks stops those hooks and leaves this module running (seen on 2.1.354).
// Both spare a plugin the organization forces on, which these settings cannot show: refused too.
// https://code.claude.com/docs/en/settings-reference#disableallhooks
const STOPS_HOOKS = {
  disableAllHooks: 'turn disableAllHooks off in their settings',
  allowManagedHooksOnly: 'ask their administrator, who sets allowManagedHooksOnly',
} as const

type Verdict = { deny?: string; warning?: string }
type Stopped = { why: string; remedy: string }

const isOn = (options: PluginOptions, key: string): boolean => options[key] === true

// Reads git_guards.py's PreToolUse JSON: a deny reason, or a warning for the model.
export function readVerdict(stdout: string): Verdict {
  if (stdout.trim() === '') return {}
  const out = JSON.parse(stdout) as {
    hookSpecificOutput?: { permissionDecision?: string; permissionDecisionReason?: string; additionalContext?: string }
  }
  const spec = out.hookSpecificOutput ?? {}
  if (spec.permissionDecision === 'deny') return { deny: spec.permissionDecisionReason ?? 'phylax refused this command.' }
  if (spec.additionalContext) return { warning: spec.additionalContext }
  return {}
}

const unreadable = (detail: string): Stopped => ({
  why: `the settings that say whether phylax's PreToolUse hook runs could not be read (${detail})`,
  remedy: 'restart Claude Code',
})

// Why the guards.json PreToolUse hook cannot be counted on under these merged settings, or
// undefined when they let it run. A value that is not plainly off counts as on.
export function hookStopped(settings: unknown): Stopped | undefined {
  if (typeof settings !== 'object' || settings === null || Array.isArray(settings)) return unreadable('not an object')
  for (const [key, remedy] of Object.entries(STOPS_HOOKS)) {
    const value = (settings as Record<string, unknown>)[key]
    if (value !== undefined && value !== false) return { why: `the ${key} setting is on, which can stop phylax's PreToolUse hook`, remedy }
  }
  return undefined
}

export const register: Register = (on, options) => {
  // Claude Code reads the commit trailer and PR footer from here, so blanking them stops the
  // lines before Claude writes them; the Bash guard below still catches one written by hand.
  if (isOn(options, 'block_attribution_trailers')) {
    on('attribution.text', { kind: ['commit', 'pr'] }, () => ({ text: '' }))
  }

  if (!GUARDS.some(key => isOn(options, key))) return
  const blocking = BLOCKING.some(key => isOn(options, key))
  const failed = (why: string) => ({
    deny:
      `phylax: the git guard ${why}, so this command was not run. Retry it in a simpler form, ` +
      'or switch the guard off in /config.',
  })

  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    // A subagent's call goes to the guards.json PreToolUse fallback, which gets its own cwd;
    // $.session.cwd() is the main thread's.
    if (e.agentId !== undefined || !GIT_OR_GH.test(e.command)) return next(e)
    // The session's id lets a deny pair with this session's next call (hooks/denial_log.py);
    // the guard runs without it rather than not at all.
    const [cwd, session] = await Promise.all([$.session.cwd(), $.session.id().catch(() => undefined)])
    // The guard takes the folder from stdin and refuses itself when the folder a guarded
    // command runs in is gone, so python3 starts from the plugin: a removed worktree as
    // the session folder would fail the spawn as if python3 were missing.
    const run = await $.process.run(['python3', `${$.plugin.root}/hooks/git_guards.py`], {
      cwd: $.plugin.root,
      stdin: JSON.stringify({ hook_event_name: 'PreToolUse', session_id: session, tool_use_id: e.tool_use_id, tool_name: 'Bash', tool_input: { command: e.command }, cwd }),
      env: Object.fromEntries(GUARDS.map(key => [`CLAUDE_PLUGIN_OPTION_${key.toUpperCase()}`, String(isOn(options, key))])),
      timeoutMs: GUARD_TIMEOUT_MS,
    }).catch((error: unknown) => {
      if (error instanceof Error && error.message.includes(HOST_HOLDS_SETTINGS)) return undefined
      throw error
    })
    // The guards.json PreToolUse hook runs inside next(e), and Claude Code hands it the call itself.
    // With no stamp it runs the same git_guards.py, and refuses the call if that fails. Settings
    // can stop that hook while this module stays loaded, so step aside only while they let it run.
    if (run === undefined) {
      const unread = (error: unknown) => unreadable(error instanceof Error ? error.message : String(error))
      const stopped = await $.settings.read().then(hookStopped, unread)
      if (stopped === undefined) return next(e)
      if (blocking) {
        return {
          deny:
            `phylax: this command names a Claude Code settings file, which only a hook may check, and ${stopped.why}. ` +
            'The command was not run. Run the git or gh part on its own, without naming the settings file (to stage that ' +
            'file, stage its folder, once `git add -n` on the folder lists nothing else, such as settings.local.json); ' +
            `or ask the user to ${stopped.remedy}, or to switch the guard off in /config.`,
        }
      }
      $.ui.log(`phylax: this command names a Claude Code settings file and ${stopped.why}, so the main-checkout warning may not run.`)
      return next(e)
    }
    const verdict = readVerdict(run.stdout)
    if (verdict.deny !== undefined) return { deny: verdict.deny }
    if (run.exitCode !== 0) {
      const reason = run.stderr.trim().split('\n')[0] || `exit ${run.exitCode}`
      if (blocking) return failed(`failed (${reason})`)
      $.ui.log(`phylax: the git guard failed (${reason}); the command ran unchecked.`)
    }
    // The guards.json fallback runs inside next(e). Naming this call there makes it stand down
    // for this call alone: any call this hook did not pass, it still checks.
    if (e.tool_use_id !== undefined) {
      const stamped = await $.env.set('PHYLAX_GUARD_CHECKED', e.tool_use_id)
      // A held write only costs a second check: the fallback runs the guard on this call too.
      if (stamped.deny !== undefined) $.ui.log(`phylax: ${stamped.deny}; the fallback checks this call again.`, { to: 'debug' })
    }
    let result
    try {
      result = await next(e)
    } finally {
      await $.env.set('PHYLAX_GUARD_CHECKED', undefined)
    }
    if (verdict.warning === undefined || result.deny !== undefined) return result
    $.ui.log(verdict.warning)
    return { ...result, context: [...(result.context ?? []), verdict.warning] }
  }).catch(($, e, next) => {
    if (next.called || !blocking) return next(e)
    return failed(`failed (${next.error.message})`)
  })
}
