#!/bin/bash
# The daily elenchus fold-back: turn the findings ledger into one catalog PR to techne, and
# open a "Mechanical check: <class>" issue for each catalogued class found in three or more
# PRs this week. Usage: foldback.sh <techne clone>. Run by a systemd user timer
# (docs/skills/elenchus.md). The curation session only reads and edits; commits, pushes, the
# PR and the issues happen here, and nothing is pushed unless the catalog is the only file
# changed, it kept its budget and classes, its tests pass and the scans ran and found nothing.
# When a check refuses the edit, a second session gets the output and one try at a repair. Each
# class entry that is still refused then goes back to its old text, and the rest is published.
#
# The catalog is written from findings of the repos on public-repos.txt alone: those are all the
# sessions are given, and the PR counts the others. An edit, and in the end the commit and the
# PR's text, may hold only what publication.py allows, and the commit it read is the one pushed.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 # a cache in the worktree would count as a change by the session

model=claude-opus-5-6
# The unit's TimeoutStartSec: systemd kills the job then, and it could not say why it failed.
job_seconds="${ELENCHUS_JOB_SECONDS:-3600}"
curate_seconds=1800
repair_seconds=900   # at most; less when the job has less left
publish_seconds=600  # kept for the checks after a repair, the push and the PR

repo="${1:?usage: foldback.sh <techne clone>}"
gh_repo="${ELENCHUS_GH_REPO:-ajbarea/techne}"
# ELENCHUS_DRY_RUN=1 runs everything but the writes to GitHub, and keeps the window.
dry="${ELENCHUS_DRY_RUN:-}"
# Text $1 as state file $2, whole or not at all: a full disk or a kill leaves the old one.
save() { echo "$1" >"$state/$2.new" && mv -f "$state/$2.new" "$state/$2"; }
advance() { [ -n "$dry" ] || save "$1" last-fold; }
owner="${gh_repo%%/*}"
state="${XDG_STATE_HOME:-$HOME/.local/state}/elenchus"
mkdir -p "$state" || { echo "elenchus-foldback: cannot make $state" >&2; exit 1; }
log="$state/foldback.log"
if [ -f "$log" ] && [ "$(stat -c %s "$log")" -gt 1048576 ]; then
    mv -f "$log" "$log.1"
fi
exec 3>&2 >>"$log" 2>&1 # 3 is the journal, when a timer runs this
wt="" # the worktree to remove at the end, once there is one
journal_lines=5
on_exit() {
    rc=$?
    if [ "$rc" != 0 ]; then
        { echo "elenchus-foldback: failed ($rc); the end of $log:"; tail -n "$journal_lines" "$log"; } >&3
    fi
    if [ -n "$wt" ]; then cleanup >&3 2>&1; fi # last: a step of it that fails ends the script
}
trap on_exit EXIT
exec 9>"$state/foldback.lock"
flock -n -E 75 9 || {
    rc=$?
    if [ "$rc" = 75 ]; then
        echo "== $(date -Is) another fold-back is running: stop"
        exit 0
    fi
    echo "cannot lock $state/foldback.lock: flock failed ($rc)" >&2
    exit 1
}
echo "== $(date -Is) fold-back starts"
here="$(dirname "${BASH_SOURCE[0]}")" # on its own line: inside `cd "$(...)"` a failure is lost
here="$(cd "$here" && pwd)"

# systemd gives a user service a PATH without the user's own folders (systemd.exec(5), $PATH),
# and claude and uv live in those. Look where their installers put them (the newest Node when
# nvm has several), then ask the user's own shell, which knows any other install.
nvm="${NVM_DIR:-$HOME/.nvm}/versions/node"
shell="${SHELL:-/bin/bash}"
# Path $1 is program $2: an executable file of that name that only the user or root can write to,
# in a folder of which the same is true. A group is the user's own when it has the user's name.
usable() {
    [ "${1##*/}" = "$2" ] && [ -f "$1" ] && [ -x "$1" ] || return
    local owner group mode others
    while read -r owner group mode; do
        others=022
        if [ "$group" = "$(id -un)" ]; then others=002; fi
        if { [ "$owner" != 0 ] && [ "$owner" != "$UID" ]; } || [ $((8#$mode & 8#$others)) != 0 ]; then
            echo "not using $1: another user can write to it or to its folder" >&2
            return 1
        fi
    done < <(stat -Lc '%u %G %a' -- "$1" "${1%/*}")
}
known_places() { # where installers put program $1, best first
    echo "$HOME/.local/bin/$1"
    printf '%s\n' "$nvm"/*/"bin/$1" | sort -rV
}
# Startup files may print, wait for a terminal or leave a child running, so the answer goes to a
# file, and every path in it is only a candidate.
shell_finds() {
    setsid -w timeout -k 2 "${ELENCHUS_SHELL_SECONDS:-10}" "$shell" -lic "command -v $1" \
        </dev/null >"$state/shell-finds" 2>/dev/null 3>&- 9>&- || true
    grep '^/' "$state/shell-finds" || true
}
have() { # true when program $1 can be run by name, after adding its folder to PATH if need be
    command -v "$1" >/dev/null && return
    local source path
    for source in known_places shell_finds; do # the shell is asked only when it has to be
        while IFS= read -r path; do
            if usable "$path" "$1"; then
                PATH="$PATH:${path%/*}"
                return
            fi
        done <<<"$("$source" "$1")"
    done
    return 1
}
missing=""
for program in claude uv gh git python3 gitleaks; do
    have "$program" && continue
    missing=1
    echo "cannot find $program: looked in PATH ($PATH), $HOME/.local/bin and $nvm/*/bin, and asked $shell" >&2
done
[ -z "$missing" ] || exit 1

# Only this job's own git settings count: not the user's or the machine's. What it needs of them
# is who commits, and gh's sign-in for the push.
GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-$(git -C "$repo" config user.name || true)}"
GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-$(git -C "$repo" config user.email || true)}"
if [ -z "$GIT_AUTHOR_NAME" ] || [ -z "$GIT_AUTHOR_EMAIL" ]; then
    echo "git has no user.name or no user.email to commit with" >&2
    exit 1
fi
export GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_ATTR_NOSYSTEM=1
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper
export GIT_CONFIG_VALUE_0='!gh auth git-credential'

day="$(date +%F)"
branch="chore/catalog-fold-$day"
fold_wt="$repo/.claude/worktrees/catalog-fold-$day"
catalog="plugins/techne/skills/elenchus/references/bug-classes.md"
if [ -e "$state/last-fold" ]; then
    since="$(cat "$state/last-fold")"
    if [ -z "$since" ]; then
        echo "$state/last-fold is empty: write the time the last merged fold ended in it, as in $(date -u -Is)" >&2
        exit 1
    fi
else
    since="$(date -u -d '1 day ago' -Is)"
fi
until="$(date -u -Is)"

# An open fold PR holds the window: the next fold waits for it, so no finding is lost to a
# PR closed unmerged and no two fold PRs conflict.
open_prs="$(gh pr list -R "$gh_repo" --state open --author "@me" --limit 200 --json headRefName \
    --jq '[.[] | select(.headRefName | startswith("chore/catalog-fold-"))] | length')"
if [ "$open_prs" != 0 ]; then
    echo "a catalog fold-back PR is still open; the window stays at $since"
    exit 0
fi

# The last fold PR, now closed: merged moves the window to its end; closed unmerged keeps it.
# The classes that PR had to leave as they were are read again from an earlier time.
again="$state/again.json"
if [ -f "$state/pending" ]; then
    read -r pend_until pend_branch <"$state/pending" || true
    if [ -z "${pend_branch:-}" ]; then
        echo "$state/pending is empty or damaged: look at it, then remove it" >&2
        exit 1
    fi
    pend_prs="$(gh pr list -R "$gh_repo" --head "$pend_branch" --state all \
        --json createdAt,state,isCrossRepository \
        --jq '.[] | select(.isCrossRepository | not) | [.createdAt, .state] | @tsv')" || {
        echo "could not read the state of the last fold PR ($pend_branch); pending kept" >&2
        exit 1
    }
    # The newest one opened since that fold began: an earlier fold of the same day has the same
    # branch. None means the run was killed before it opened its PR.
    pend_state="$(awk -v from="${pend_until%+*}" '$1 >= from { print $2; exit }' <<<"$pend_prs")"
    if [ -z "$pend_state" ]; then
        echo "no PR came of $pend_branch: its run was cut off, so the window stays at $since." \
            "If the branch is still on GitHub, delete it by hand"
    fi
    if [ "$pend_state" = MERGED ]; then
        if [ -n "$dry" ]; then
            again="$state/again-next.json"
        elif [ -f "$state/again-next.json" ]; then
            mv -f "$state/again-next.json" "$again"
        fi
        advance "$pend_until"
        since="$pend_until"
    fi
    [ -n "$dry" ] || rm -f -- "${state:?}/pending"
fi
find "${state:?}" -maxdepth 1 \( -name 'catalog-*.md' -o -name 'plan-*.json' -o -name 'again-2*.json' \) -mtime +14 -delete

git -C "$repo" fetch -q origin
if [ -d "$fold_wt" ] || git -C "$repo" rev-parse -q --verify "refs/heads/$branch" >/dev/null; then
    echo "$fold_wt or branch $branch exists from an earlier run today: look at it, then remove both" >&2
    exit 1
fi
# The repos an incident may name come from one list, which the catalog's test reads too. It is
# read where that test will run, on main, and every name on it must be public today.
public_list="plugins/techne/skills/elenchus/scripts/public-repos.txt"
listed="$(git -C "$repo" show "origin/main:$public_list" | sed -e '/^#/d' -e '/^$/d' | sort -u)"
[ -n "$listed" ] || { echo "$public_list on main names no repo" >&2; exit 1; }
live="$(gh repo list "$owner" --visibility public --limit 1000 --json name --jq '.[].name' | sort -u)"
gone="$(comm -23 <(echo "$listed") <(echo "$live"))"
if [ -n "$gone" ]; then
    echo "not a public repo of $owner now: ${gone//$'\n'/, }. Take it off $public_list and out of the catalog" >&2
    exit 1
fi
public="${listed//$'\n'/, }"
private="$(gh repo list "$owner" --visibility private --limit 10000 --json name --jq '.[].name')"
private="${private//$'\n'/, }"
current="$state/catalog-$day.md"
git -C "$repo" show "origin/main:$catalog" >"$current"
plan="$state/plan-$day.json"
python3 "$here/ledger.py" fold --catalog "$current" --since "$since" --until "$until" \
    --again "$again" >"$plan"

# Catalogued, unretired classes found in three or more PRs this week: one issue each.
slugs="$(python3 -c '
import json, re, sys
for cls, v in json.load(open(sys.argv[1]))["ladder"].items():
    if v["rung"] == "mechanical" and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", cls):
        print(cls)
' "$plan")"
for cls in $slugs; do
    title="Mechanical check: $cls"
    # Any issue with this title, open or closed, means the class was escalated once already.
    have="$(gh issue list -R "$gh_repo" --state all --limit 200 --search "\"$title\" in:title" \
        --json title --jq "[.[] | select(.title == \"$title\")] | length")"
    if [ "$have" = 0 ] && [ -n "$dry" ]; then
        echo "dry run: would open issue '$title'"
    elif [ "$have" = 0 ]; then
        gh issue create -R "$gh_repo" --label enhancement --title "$title" --body \
"Reviewers found class \`$cls\` in three or more PRs this week (elenchus ledger, $day). Per the escalation ladder, it gets a mechanical check (a lint rule, a test or a hook) so no review round is spent on it again. When the check lands and this issue is closed as completed, the next fold marks the class retired in the catalog."
    fi
done

# Mechanical-check issues the owner closed as completed inside this window (REST search:
# gh issue list has no stateReason before gh 2.5x).
retired="$(gh api -X GET search/issues --paginate \
    -f q="repo:$gh_repo is:issue is:closed reason:completed author:$owner \"Mechanical check:\" in:title" \
    --jq '.items[] | [.title, .closed_at] | @tsv' |
    python3 -c '
import json, os, sys
since, until, again = sys.argv[1:]
again = json.load(open(again)) if os.path.exists(again) else {}
rows = [l.rstrip("\n").split("\t") for l in sys.stdin if l.startswith("Mechanical check: ")]
closed = {title.split(": ", 1)[1]: at for title, at in rows}
print(json.dumps([c for c, at in closed.items() if again.get(c, {}).get("since", since) <= at < until]))
' "$since" "$until" "$again")"
records="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["records"])' "$plan")"
if [ "$records" = 0 ] && [ "$retired" = "[]" ]; then
    echo "no new findings or retirements since $since"
    advance "$until"
    exit 0
fi
python3 - "$plan" "$retired" <<'PY'
import json, sys
p = json.load(open(sys.argv[1]))
# A class found again after its check closed is not retired yet: the check did not hold.
p["retired"] = [c for c in json.loads(sys.argv[2]) if c not in p["retired_but_found"]]
json.dump(p, open(sys.argv[1], "w"), indent=1)
PY

git -C "$repo" worktree add -q "$fold_wt" -b "$branch" origin/main
published="" # the commit on GitHub, while no PR is known to have come of it
# Delete the branch again, unless gh opened the PR and failed after that.
unpublish() {
    local at prs
    at="$(git -C "$repo" ls-remote origin "refs/heads/$branch" | cut -f1)" || at=unknown
    [ -n "$at" ] || return 0
    prs="$(gh pr list -R "$gh_repo" --head "$branch" --state open --json number --jq length)" || {
        echo "could not ask whether $branch has a PR, so it stays; the next run asks again"
        return 0
    }
    if [ "$prs" != 0 ]; then
        echo "the PR of $branch is open"
        return 0
    fi
    rm -f -- "${state:?}/pending"
    if git -C "$repo" push -q --no-follow-tags --force-with-lease="refs/heads/$branch:$published" \
        origin ":refs/heads/$branch"; then
        echo "no PR came of $branch, so it is deleted from GitHub; the window stays at $since"
    else
        echo "no PR came of $branch and it could not be deleted: delete it on GitHub by hand"
    fi
}
cleanup() {
    [ -z "$published" ] || unpublish || true
    rm -rf -- "${state:?}/curate-${day:?}"
    git -C "$repo" worktree remove --force "${wt:?}" 2>/dev/null || true
    # The pushed branch lives on GitHub for its PR; the local copy is not kept.
    git -C "$repo" branch -D "${branch:?}" >/dev/null 2>&1 || true
}
wt="$fold_wt"
base="$(git -C "$wt" rev-parse HEAD)"
stop() {
    echo "$1; nothing pushed" >&2
    exit 1
}
words="$(git -C "$repo" rev-parse --path-format=absolute --git-path info/private-words)"
publication() { # command $1 of publication.py, with what every one of them reads
    python3 "$here/publication.py" "$1" --repo "$wt" --base "$base" --plan "$plan" \
        --public "$public" --private "$private" --private-words "$words" --owner "$owner" "${@:2}"
}
# The curator reads a plan made for it, in a folder of its own: never the ledger or the full plan.
cur="$state/curate-$day"
mkdir -p "$cur"
usable="$(publication session-plan --out "$cur")" ||
    stop "the session's plan could not be made"
if [ "$usable" = 0 ]; then
    echo "no finding since $since that the catalog can be written from, of $records, and no retirement"
    advance "$until"
    exit 0
fi
# Session prompt $1 and the rule for the text, with the paths and the repo list filled in.
prompt() {
    sed -e "s|{plan}|$cur/plan.json|" -e "s|{failure}|$cur/failure.txt|" \
        -e "s|{words}|$cur/words.txt|" -e "s|{public}|$public|" "$here/$1" "$here/text-rule.md"
}
# One session with prompt $3, for at most $1 seconds and $2 turns. Restricted: no user settings,
# hooks, plugins or MCP servers; file tools stay in the worktree and the plan's folder; no Bash,
# so nothing the session writes can run; and no auto memory or CLAUDE.md, the user's own included,
# since those could hold anything (https://code.claude.com/docs/en/env-vars, 2026-12).
session() {
    (cd "$wt" && CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 \
        timeout -k 30 "$1" claude -p "$3" --model "$model" --restricted --tools "Read,Edit,Glob,Grep" \
        --strict-mcp-config --add-dir "$cur" --permission-mode acceptEdits --max-turns "$2" \
        --no-session-persistence --output-format text)
}
changes() { git -C "$wt" status --porcelain --ignored --untracked-files=all; }
catalog_tests=(uv run pytest -q --tb=short tests/test_bug_classes.py)
fault="" # what the checks found wrong with the edit; not a file, which a full disk leaves empty
# Every check of the edit, so that one repair sees all there is to fix: false when one refuses it,
# with the reasons in fault. A check that could not run ends the job: no session can repair that.
accepted() {
    local out rc
    fault=""
    (cd "$wt" && uv sync -q) || stop "uv sync failed"
    rc=0
    out="$(cd "$wt" && "${catalog_tests[@]}" 2>&1)" || rc=$?
    case "$rc" in
    0) ;;
    1) fault+="catalog tests failed:"$'\n'"$out"$'\n' ;;
    *) stop "the catalog tests did not run ($rc): $out" ;;
    esac
    # The scan skips (exit 0, SKIP on stderr) when gh cannot list private repos: unattended,
    # a skipped scan is a failed one.
    rc=0
    out="$(cd "$wt" && uv run python scripts/check_private_names.py 2>&1)" || rc=$?
    if grep -q '^SKIP' <<<"$out"; then stop "private-name scan skipped: $out"; fi
    case "$rc" in
    0) ;;
    1) fault+="private-name scan failed:"$'\n'"$out"$'\n' ;;
    *) stop "the private-name scan did not run ($rc): $out" ;;
    esac
    # The rule for the text itself. Python exits 1 on a crash as well, but then it prints nothing.
    rc=0
    out="$(publication edit)" || rc=$?
    case "$rc:${out:+said}" in
    0:) ;;
    1:said) fault+="the text or the size of the catalog was refused:"$'\n'"$out"$'\n' ;;
    *) stop "the check of the edit's text did not run ($rc)" ;;
    esac
    [ -z "$fault" ]
}
refuse() { # the log's end, and so the journal, gets the first lines of what was wrong
    local said
    said="$1; nothing pushed, and the window stays at $since. The failure starts:
$(head -n 12 <<<"$fault" | cut -c1-400)"
    echo "$said" >&2
    journal_lines="$(wc -l <<<"$said")"
    exit 1
}

session "$curate_seconds" 60 "$(prompt curate.md)" || stop "curation session failed or timed out"
changed="$(changes)"
if [ -z "$changed" ]; then
    echo "the session made no edit; the window stays at $since, so its findings are read again"
    exit 0
fi
[ "$changed" = " M $catalog" ] || stop "curation changed more than the catalog: $changed"
put_back=""
if ! accepted; then
    echo "the checks refused the edit; one repair follows"
    echo "$fault"
    echo "$fault" >"$cur/failure.txt"
    # What the checks left behind (.venv, caches) goes, so the repair starts from the edit alone
    # and cannot change what the next checks run.
    git -C "${wt:?}" clean -qffdX
    left=$((job_seconds - SECONDS - publish_seconds))
    [ "$left" -le "$repair_seconds" ] || left="$repair_seconds"
    if [ "$left" -le 0 ]; then
        echo "no time left for a repair"
    else
        session "$left" 30 "$(prompt repair.md)" || echo "the repair session failed or timed out"
    fi
    changed="$(changes)"
    [ "$changed" = " M $catalog" ] ||
        refuse "the repair undid the edit or changed more than the catalog (${changed:-no change})"
    if ! accepted; then
        echo "the checks refused the edit again; each entry they refuse is put back"
        echo "$fault"
        put_back="$(publication keep --tests "${catalog_tests[@]}")" ||
            stop "the entries could not be checked one by one"
        [ -n "$(git -C "$wt" status --porcelain -- "$catalog")" ] ||
            refuse "the checks refused every entry of the edit"
        accepted || refuse "the checks refused what was left of the edit"
    fi
fi
again_next="$state/again-$day.json"
left_out="$(publication missed --put-back "$put_back" --again "$again" --next "$again_next")" ||
    stop "what this fold leaves out could not be noted for the next one"
echo "$left_out"
message="docs(elenchus): fold the findings ledger into the catalog ($day)"
title="docs(elenchus): catalog fold-back, $day"
body="The daily fold of the elenchus findings ledger from $since to $until: incidents for catalogued classes, new classes seen in two or more PRs, and classes whose mechanical check landed. Review the catalog diff before merging; the next fold waits until this PR is merged or closed.

$left_out"
git -C "$wt" add "$catalog"
git -C "$wt" commit -q -m "$message"
commit="$(git -C "$wt" rev-parse HEAD)"
rc=0
out="$(publication commit --commit "$commit" --branch "$branch" --title "$title" --body "$body")" || rc=$?
case "$rc:${out:+said}" in
0:) ;;
1:said) stop "the commit or the PR's text was refused: $out" ;;
*) stop "the check of the commit gave no verdict ($rc)" ;;
esac
if [ -n "$dry" ]; then
    echo "dry run: would commit, push and open a PR with:"
    git -C "$wt" show --stat --format=%s "$commit"
    exit 0
fi
published="$commit"
git -C "$wt" push -q --no-follow-tags origin "$commit:refs/heads/$branch"
# The window moves only when this PR merges (checked at the next run), so findings in a
# fold PR closed unmerged are folded again.
[ -f "$state/last-fold" ] || save "$since" last-fold
mv -f "$again_next" "$state/again-next.json"
save "$until $branch" pending
gh pr create -R "$gh_repo" --head "$branch" --base main --label documentation \
    --assignee "$owner" --title "$title" --body "$body"
published=""
# The owner's own labels, one at a time and only now: gh refuses a label the repo lacks, and that
# must cost neither the PR nor the next label.
asked="${ELENCHUS_PR_LABELS:-}"
IFS=, read -ra labels <<<"${asked//$'\n'/,}"
for label in "${labels[@]}"; do
    label="${label#"${label%%[![:space:]]*}"}"
    label="${label%"${label##*[![:space:]]}"}"
    [ -n "$label" ] || continue
    timeout 60 gh pr edit "$branch" -R "$gh_repo" --add-label="$label" ||
        echo "the PR is open without the label '$label' of ELENCHUS_PR_LABELS: gh could not add it"
done
echo "== $(date -Is) fold-back done"
