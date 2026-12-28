"""What a session may be made of for the setup check to say `ready`: each start flag, CLAUDE*
variable and settings key that is known to leave hooks and plugins as they are, under the reason.
A name that is not here is "not proven", so a new one is safe to leave out.

Checked on 2026-12-27 against https://code.claude.com/docs/en/cli-reference, /env-vars and
/settings-reference.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

# "=1": the flag takes the next argument, whatever that is. Any other value a flag can take starts
# with no "-", so it reads the same as a prompt.
_FLAGS = {
    "picks or names the conversation": """
        --continue -c --resume -r --fork-session --from-pr --session-id=1 --name=1 -n=1""",
    "picks the model, or how it answers": """
        --model=1 --fallback-model=1 --effort=1 --autocompact=1 --system-prompt=1
        --system-prompt-file=1 --append-system-prompt=1 --append-system-prompt-file=1
        --system-prompt-snapshot=1""",
    "decides permissions, and hooks run before those": """
        --permission-mode=1 --dangerously-skip-permissions --allow-dangerously-skip-permissions
        --allowedTools=1 --allowed-tools=1 --disallowedTools=1 --disallowed-tools=1 --tools=1""",
    "adds or drops tools that no phylax hook needs": """
        --mcp-config=1 --strict-mcp-config --chrome --no-chrome""",
    "changes what is shown or logged, or who can watch": """
        --verbose --debug -d --debug-file=1 --ax-screen-reader --remote-control --rc
        --remote-control-session-name-prefix=1""",
    "picks the folder, which the check is given": "--worktree -w",
    "the check reads what it gives, and hands it to Claude Code": "--settings=1",
}

# Left out on purpose: those that change what a hook reads, such as the transcript.
_VARIABLES = {
    "the check starts each call through it": "CLAUDE_CODE_SHELL_PREFIX",
    "picks the model, its provider or its effort": """
        CLAUDE_CODE_SUBAGENT_MODEL CLAUDE_CODE_EFFORT_LEVEL CLAUDE_CODE_DISABLE_FAST_MODE
        CLAUDE_CODE_DISABLE_THINKING CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING
        CLAUDE_CODE_DISABLE_1M_CONTEXT CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX
        CLAUDE_CODE_USE_FOUNDRY CLAUDE_CODE_SKIP_BEDROCK_AUTH CLAUDE_CODE_SKIP_VERTEX_AUTH
        CLAUDE_CODE_SKIP_FOUNDRY_AUTH CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CODE_API_KEY_HELPER_TTL_MS""",
    "sets a size, a number or a time": """
        CLAUDE_CODE_MAX_OUTPUT_TOKENS CLAUDE_CODE_AUTO_COMPACT_WINDOW
        CLAUDE_AUTOCOMPACT_PCT_OVERRIDE CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS
        CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS CLAUDE_CODE_MAX_SUBAGENTS_PER_SESSION
        CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH CLAUDE_CODE_MAX_TOOL_USE_CONCURRENCY""",
    "changes what is shown, logged or sent": """
        CLAUDE_CODE_ENABLE_TELEMETRY CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC
        CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY CLAUDE_CODE_DEBUG_LOGS_DIR
        CLAUDE_CODE_DEBUG_LOG_LEVEL CLAUDE_CODE_PROPAGATE_TRACEPARENT CLAUDE_CODE_NO_FLICKER
        CLAUDE_CODE_DISABLE_TERMINAL_TITLE CLAUDE_CODE_SYNTAX_HIGHLIGHT CLAUDE_CODE_HIDE_CWD
        CLAUDE_CODE_DISABLE_MOUSE CLAUDE_CODE_SCROLL_SPEED CLAUDE_CODE_ACCESSIBILITY""",
    "changes a feature that no phylax hook needs": """
        CLAUDE_CODE_DISABLE_AUTO_MEMORY CLAUDE_CODE_DISABLE_CLAUDE_MDS CLAUDE_CODE_DISABLE_CRON
        CLAUDE_CODE_DISABLE_BACKGROUND_TASKS CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS
        CLAUDE_CODE_DISABLE_FILE_CHECKPOINTING CLAUDE_CODE_ENABLE_TASKS CLAUDE_CODE_SHELL
        CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR CLAUDE_CODE_PLUGIN_PREFER_HTTPS""",
    # Not in the docs, so judged by its name and by the `attribution` setting's sessionUrl.
    "leaves the link to the session out of commits and pull requests": """
        CLAUDE_CODE_SUPPRESS_SESSION_ATTRIBUTION""",
}

# The keys of the settings reference that are left out, on purpose: `agent` (an agent has tool rules
# and can have hooks), `processWrapper` (it starts Claude Code's background processes), those that
# pick, add or refuse plugins (appendPlugins, prependPlugins, blockedMarketplaces, channelsEnabled,
# strictKnownMarketplaces, strictPluginOnlyCustomization, allowedChannelPlugins,
# disableCommandPluginSources, disableSideloadFlags), and those that bring in settings this check
# does not read (policyHelper, parentSettingsBehavior, managedSourcesBehavior,
# forceRemoteSettingsRefresh, wslInheritsWindowsSettings).
_SETTINGS = {
    "the check reads what is in it": "env enabledPlugins",
    "adds hooks, marketplaces or options, and takes none away": """
        hooks extraKnownMarketplaces pluginConfigs""",
    "decides which web addresses a hook may call, and phylax's hooks call none": """
        allowedHttpHookUrls httpHookAllowedEnvVars""",
    "adds or drops tools, skills or connectors that no phylax hook needs": """
        enableAllProjectMcpServers enabledMcpjsonServers disabledMcpjsonServers allowedMcpServers
        deniedMcpServers allowManagedMcpServersOnly managedMcpServers allowAllClaudeAiMcps
        disableClaudeAiConnectors disableDirectMcpSkills syncClaudeAiSkills syncClaudeAiPlugins
        disableBundledSkills disableSkillShellExecution skillOverrides
        allowClaudeInChromeWithManagedMcp claudeInChromeDefaultEnabled""",
    "decides permissions, and hooks run before those": """
        permissions sandbox autoMode useAutoModeDuringPlan skipAutoPermissionPrompt
        skipDangerousModePermissionPrompt disableAutoMode allowManagedPermissionRulesOnly
        skipWebFetchPreflight isolatePeerMachines""",
    "picks the model, or how it answers": """
        model fallbackModel availableModels modelOverrides modelSettings advisorModel effortLevel
        maxEffortLevel ultracode fastMode alwaysThinkingEnabled showThinkingSummaries
        outputStyle language promptCacheTtl subagentPromptCacheTtl autoCompactEnabled
        autoCompactWindow modelPicker deniedModels enforceAvailableModels availableModelsMatch
        fastModePerSessionOptIn switchModelsOnFlag modelPricing skillListingBudgetFraction
        skillListingMaxDescChars idleCompaction precomputeCompactionEnabled bashOutputMaxChars
        taskOutputMaxChars workflowSizeGuideline teammateDefaultModel claudeMd""",
    "changes what is shown or logged": """
        $schema statusLine theme tui verbose viewMode editorMode syntaxHighlightingDisabled
        spinnerTipsEnabled spinnerTipsOverride spinnerVerbs prefersReducedMotion axScreenReader
        showTurnDuration terminalProgressBarEnabled terminalTitleFromRename autoScrollEnabled
        wheelScrollAccelerationEnabled preferredNotifChannel agentPushNotifEnabled
        inputNeededNotifEnabled awaySummaryEnabled promptSuggestionEnabled footerLinksRegexes
        companyAnnouncements copyOnSelect timeFormat timeZone otelHeadersHelper bashEditDiffEnabled
        copyFullResponse diffTool emojiCompletionEnabled externalEditorContext feedbackDrafts
        feedbackSurveyRate keybindingFlavor leftArrowOpensAgents maxProseWidth
        permissionExplainerEnabled pluginSuggestionMarketplaces pluginTrustMessage
        prStatusFooterEnabled prUrlTemplate showClearContextOnPlanAccept showNotificationPreviews
        spellcheck vimInsertModeRemaps""",
    "changes a feature that no phylax hook needs": """
        cleanupPeriodDays autoMemoryEnabled autoMemoryDirectory plansDirectory claudeMdExcludes
        fileCheckpointingEnabled fileSuggestion respectGitignore includeGitInstructions
        attribution includeCoAuthoredBy attributionProject attributionProjectPolicy worktree
        teammateMode crossSessionInbound remoteControlAtStartup disableRemoteControl remote voice
        voiceEnabled askUserQuestionTimeout dialogExpiry autoContinueAtUsageLimit
        autoConnectIde autoInstallIdeExtension defaultToAgentsView disableAgentView
        disableArtifact enableArtifact disableWorkflows enableWorkflows
        workflowKeywordTriggerEnabled disableDeepLinkRegistration
        disableWindowsBashCommandSplit""",
    "sets up the desktop app, whose own sessions are not proven in any case": """
        desktopMcpServersListScope desktopSessionCleanupPeriodDays disableDesktopLocalSessions
        browserExternalPageTools disableBrowserExternalNavigation disableRemotePreviewScripts
        disableMobileSimulatorTools allowMobileSimulatorToolsOutsideSandbox
        sshConfigs sshHostAllowlist sshHostCommands""",
    "reads only the `!` commands that the user types": "defaultShell respondToBashCommands",
    "signs in, or updates Claude Code": """
        apiKeyHelper awsAuthRefresh awsCredentialExport gcpAuthRefresh forceLoginMethod
        forceLoginOrgUUID autoUpdatesChannel minimumVersion customHeadersHelper
        enforceAnthropicSignIn allowedAdminConsoleOrgUUIDs allowedProviders
        allowNestedModelAccessUnderForceLogin forceLoginGatewayUrl gatewayInternalNetworks
        inferenceIdpOidc requiredMinimumVersion requiredMaximumVersion""",
}

# {flag: whether it takes the next argument}
FLAGS = {name.partition("=")[0]: "=" in name for names in _FLAGS.values() for name in names.split()}
VARIABLES = {name for names in _VARIABLES.values() for name in names.split()}
SETTINGS = {name for names in _SETTINGS.values() for name in names.split()}
# Harmless while it is `false`, which is what Claude Code does without it.
WHEN_FALSE = {"disableAllHooks", "allowManagedHooksOnly"}
# Harmless where the session was started: the hooks, the check and Claude Code then read the same
# folder.
AT_START = {"CLAUDE_CONFIG_DIR", "CLAUDECODE"}
# What Claude Code puts into each command it starts. It tells the command about the session, so it
# changes nothing in the session itself.
IN_A_COMMAND = {
    *("CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH"),
    *("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_BRIDGE_SESSION_ID"),
    *("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN"),
    # Not in the docs; seen in commands of 2.1.357, and neither in the session's own start nor in
    # its settings.
    *("CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_PERSONS_COREDUMP_FILTER"),
    *("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS"),
}
