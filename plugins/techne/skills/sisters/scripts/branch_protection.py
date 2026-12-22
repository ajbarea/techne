#!/usr/bin/env python3
"""Check whether each sister's default branch requires status checks (check 8).

Usage:
    branch_protection.py [--table | --json] WORKSPACE REPO [REPO ...]

Per repo, resolves the GitHub slug from its origin remote and inspects its
default branch via `gh`:
  - `GET /repos/{owner}/{repo}` for `default_branch`, `allow_auto_merge`, and `permissions`
  - `GET /repos/{owner}/{repo}/branches/{branch}/protection` (classic branch protection)
  - `GET /repos/{owner}/{repo}/rules/branches/{branch}` (repository rulesets)

A default branch is:
  - `covered` when either classic protection or a ruleset `required_status_checks`
    rule requires at least one status check
  - `not covered` when both sources succeed (404 / empty counts as none) and
    require zero checks; queries recent PR check runs to suggest a `gh api`
    command naming the CI checks the repo already runs
  - `unknown` when an API error or missing permission prevents reading coverage
    (never reported as `covered`)

Always exits 0; one broken repo never stops the others.
"""

# research(2026-12): docs.github.com/en/rest/branches/branch-protection (GET/PUT branch
# protection, PATCH required_status_checks, 404 "Branch not protected" vs "Not Found" without
# admin access), docs.github.com/en/rest/repos/rules#get-rules-for-a-branch (active
# required_status_checks, deletion, and non_fast_forward rules), and
# docs.github.com/en/rest/checks/runs#list-check-runs-for-a-git-reference.

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
import techne_config as tc  # ty: ignore[import-not-found]
from git_env import github_slug, without_repo_overrides  # ty: ignore[import-not-found]

GH = os.environ.get("TECHNE_GH", "gh")
HTTP_STATUS_LINE = re.compile(r"^HTTP/\S+\s+(\d{3})\b")
HTTP_ERR_STATUS = re.compile(r"\bHTTP\s+(\d{3})\b")


@dataclass(frozen=True)
class ApiResult:
    status: int | None
    data: object
    error: str | None = None


@dataclass(frozen=True)
class RepoReport:
    repo: str
    slug: str | None
    branch: str | None
    status: str  # "covered" | "not covered" | "unknown"
    required_checks: list[str]
    sources: list[str]
    allow_auto_merge: bool | None
    drift: list[str]
    notes: list[str]
    suggested_checks: list[str]
    fix_command: str | None


def gh(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([GH, *args], capture_output=True, text=True, timeout=30)


def _split_http(raw: str) -> tuple[str, str] | None:
    if not raw.startswith("HTTP/"):
        return None
    candidates = [(raw.index(sep), sep) for sep in ("\r\n\r\n", "\n\n") if sep in raw]
    if not candidates:
        return raw, ""
    _, sep = min(candidates)
    head, body = raw.split(sep, 1)
    return head, body


def gh_api_get(endpoint: str) -> ApiResult:
    """Call `gh api -i <endpoint>` and return parsed HTTP status, JSON body, and any error."""
    try:
        proc = gh("api", "-i", endpoint)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ApiResult(None, None, type(exc).__name__)

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""

    split = _split_http(stdout)
    if split is not None:
        head, body = split
        while (nested := _split_http(body.lstrip("\r\n"))) is not None:
            head, body = nested
        first_line = head.splitlines()[0] if head.splitlines() else ""
        m = HTTP_STATUS_LINE.match(first_line)
        status = int(m.group(1)) if m else None
        data: object = None
        if body.strip():
            try:
                data = json.loads(body)
            except ValueError:
                return ApiResult(status, None, f"HTTP {status} (invalid JSON)")
        if status is not None and status >= 400:
            msg = data.get("message") if isinstance(data, dict) else None
            err = str(msg) if msg else f"HTTP {status}"
            return ApiResult(status, data, err)
        return ApiResult(status, data, None)

    if proc.returncode == 0:
        if not stdout.strip():
            return ApiResult(200, None, None)
        try:
            return ApiResult(200, json.loads(stdout), None)
        except ValueError:
            return ApiResult(None, None, "gh printed invalid JSON")

    err_text = stderr.strip() or stdout.strip()
    first_err = err_text.splitlines()[0][:120] if err_text else f"gh exited {proc.returncode}"
    m = HTTP_ERR_STATUS.search(err_text)
    status = int(m.group(1)) if m else None
    data = None
    if stdout.strip():
        try:
            data = json.loads(stdout)
            if status is None and isinstance(data, dict) and str(data.get("status", "")).isdigit():
                status = int(data["status"])
        except ValueError:
            pass
    return ApiResult(status, data, first_err)


def slug(root: Path) -> tuple[str | None, str | None]:
    """Return `(owner/name, None)` from git origin, or `(None, reason)`."""
    if not (root / ".git").exists():
        return None, f"not a git repository at {root}"
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
            env=without_repo_overrides(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"git remote failed ({type(exc).__name__})"
    url = proc.stdout.strip()
    if proc.returncode != 0 or not url:
        return None, "no origin remote"
    parsed = github_slug(url)
    if not parsed:
        return None, "no GitHub origin"
    return f"{parsed[0]}/{parsed[1]}", None


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _classic_checks(data: dict[str, object]) -> list[str]:
    rsc = data.get("required_status_checks")
    if not isinstance(rsc, dict):
        return []
    found: list[str] = []
    for item in rsc.get("checks") or []:
        if isinstance(item, dict):
            ctx = item.get("context")
            if isinstance(ctx, str) and ctx:
                found.append(ctx)
    for ctx in rsc.get("contexts") or []:
        if isinstance(ctx, str) and ctx:
            found.append(ctx)
    return _dedupe(found)


def _ruleset_info(rules: list[object]) -> tuple[list[str], bool, bool]:
    """Return `(required_checks, blocks_force_push, blocks_deletion)` from active rules."""
    checks: list[str] = []
    blocks_fp = False
    blocks_del = False
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        rtype = rule.get("type")
        if rtype == "required_status_checks":
            params = rule.get("parameters")
            if isinstance(params, dict):
                for item in params.get("required_status_checks") or []:
                    if isinstance(item, dict):
                        ctx = item.get("context")
                        if isinstance(ctx, str) and ctx:
                            checks.append(ctx)
        elif rtype == "non_fast_forward":
            blocks_fp = True
        elif rtype == "deletion":
            blocks_del = True
    return _dedupe(checks), blocks_fp, blocks_del


def recent_pr_checks(repo_slug: str, default_branch: str) -> tuple[list[str], str | None]:
    """Return `(check_names, note)` from recent PR check runs targeting `default_branch`."""
    pulls_res = gh_api_get(
        f"repos/{repo_slug}/pulls?state=all&sort=updated&direction=desc&per_page=10"
    )
    if pulls_res.status != 200 or not isinstance(pulls_res.data, list):
        err = pulls_res.error or f"HTTP {pulls_res.status}"
        return [], f"recent PRs not read ({err})"

    def _base_ref(pr: object) -> str | None:
        if not isinstance(pr, dict):
            return None
        base = pr.get("base")
        return base.get("ref") if isinstance(base, dict) else None

    # Only PRs into the default branch: another branch's checks may never run here.
    candidates = [pr for pr in pulls_res.data if _base_ref(pr) == default_branch][:5]
    if not candidates:
        return [], f"no recent PRs into {default_branch}"

    # Keep only checks every read PR ran, so a one-off job (a Dependabot-only step,
    # a path-filtered workflow, a push-only run on the head SHA) is never suggested:
    # requiring a check that some PRs never report blocks them for good.
    per_pr: list[list[str]] = []
    last_err: str | None = None
    for pr in candidates:
        head = pr.get("head") if isinstance(pr, dict) else None
        sha = head.get("sha") if isinstance(head, dict) else None
        if not isinstance(sha, str) or not sha:
            continue
        cr_res = gh_api_get(f"repos/{repo_slug}/commits/{sha}/check-runs?per_page=100")
        if cr_res.status != 200 or not isinstance(cr_res.data, dict):
            last_err = f"check runs not read ({cr_res.error or f'HTTP {cr_res.status}'})"
            continue
        runs = cr_res.data.get("check_runs")
        if not isinstance(runs, list):
            continue
        names: list[str] = []
        for run in runs:
            if not isinstance(run, dict):
                continue
            if run.get("conclusion") in {"skipped", "neutral"}:
                continue
            app = run.get("app")
            # Third-party apps (GitGuardian, Codecov) are left out: requiring one makes
            # every merge depend on that service staying up.
            if isinstance(app, dict) and app.get("slug") not in (None, "github-actions"):
                continue
            name = run.get("name")
            if isinstance(name, str) and name:
                names.append(name)
        if names:
            per_pr.append(_dedupe(names))

    if per_pr:
        common = set.intersection(*(set(n) for n in per_pr))
        kept = [n for n in per_pr[0] if n in common]
        if kept:
            return kept, None
        return [], "no CI check ran on every recent PR"
    return [], last_err or "no recent PR CI check runs found"


PUT_OPTIONAL_FLAGS = (
    "required_linear_history",
    "block_creations",
    "required_conversation_resolution",
    "lock_branch",
    "allow_fork_syncing",
)


def _actors(raw: object) -> dict[str, list[str]] | None:
    """Turn a GET actor block (users/teams/apps objects) into the PUT shape (logins/slugs)."""
    if not isinstance(raw, dict):
        return None
    return {
        "users": [
            u["login"] for u in raw.get("users") or [] if isinstance(u, dict) and "login" in u
        ],
        "teams": [t["slug"] for t in raw.get("teams") or [] if isinstance(t, dict) and "slug" in t],
        "apps": [a["slug"] for a in raw.get("apps") or [] if isinstance(a, dict) and "slug" in a],
    }


def _put_protection_base(prot: dict[str, object]) -> dict[str, object]:
    """Extract existing classic protection settings to preserve when PUTting required checks."""
    ea = prot.get("enforce_admins")
    fp = prot.get("allow_force_pushes")
    ad = prot.get("allow_deletions")

    reviews: dict[str, object] | None = None
    raw_reviews = prot.get("required_pull_request_reviews")
    if isinstance(raw_reviews, dict):
        reviews = {
            k: raw_reviews[k]
            for k in (
                "dismiss_stale_reviews",
                "require_code_owner_reviews",
                "required_approving_review_count",
                "require_last_push_approval",
            )
            if k in raw_reviews
        }

        # PUT resets every field it is not given, so the actor lists carry over too.
        for key in ("dismissal_restrictions", "bypass_pull_request_allowances"):
            actors = _actors(raw_reviews.get(key))
            if actors is not None:
                reviews[key] = actors

    base: dict[str, object] = {
        "enforce_admins": bool(ea.get("enabled", False)) if isinstance(ea, dict) else False,
        "required_pull_request_reviews": reviews,
        "restrictions": _actors(prot.get("restrictions")),
        "allow_force_pushes": bool(fp.get("enabled", False)) if isinstance(fp, dict) else False,
        "allow_deletions": bool(ad.get("enabled", False)) if isinstance(ad, dict) else False,
    }
    # The optional PUT fields default to false when left out, which would switch off
    # protections the branch already has; copy each one as it stands.
    for key in PUT_OPTIONAL_FLAGS:
        raw = prot.get(key)
        if isinstance(raw, dict) and "enabled" in raw:
            base[key] = bool(raw["enabled"])
    return base


def build_fix_command(
    repo_slug: str,
    branch: str,
    *,
    classic_has_rsc: bool,
    classic_strict: bool = False,
    classic_base: dict[str, object] | None,
    ci_checks: list[str],
) -> str:
    """Build the suggested `gh api` command (printed only, never run) to require CI checks."""
    encoded_branch = urllib.parse.quote(branch, safe="")
    check_names = ci_checks or ["<CI_CHECK_NAME>"]
    checks_payload = [{"context": name} for name in check_names]
    if classic_has_rsc:
        payload: dict[str, object] = {"strict": classic_strict, "checks": checks_payload}
        body = json.dumps(payload, separators=(",", ":"))
        return (
            f"printf '%s' {shlex.quote(body)} "
            f"| gh api -X PATCH repos/{repo_slug}/branches/{encoded_branch}"
            "/protection/required_status_checks --input -"
        )
    base = classic_base or {
        "enforce_admins": False,
        "required_pull_request_reviews": None,
        "restrictions": None,
        "allow_force_pushes": False,
        "allow_deletions": False,
    }
    payload = {
        "required_status_checks": {"strict": False, "checks": checks_payload},
        **base,
    }
    body = json.dumps(payload, separators=(",", ":"))
    return (
        f"printf '%s' {shlex.quote(body)} "
        f"| gh api -X PUT repos/{repo_slug}/branches/{encoded_branch}/protection --input -"
    )


def inspect_repo(workspace: Path, repo_name: str) -> RepoReport:
    """Inspect a single sister repo's default branch protection and rulesets."""
    repo_slug, slug_err = slug(tc.named_checkout(workspace, repo_name))
    if not repo_slug:
        return RepoReport(
            repo=repo_name,
            slug=None,
            branch=None,
            status="unknown",
            required_checks=[],
            sources=[],
            allow_auto_merge=None,
            drift=[],
            notes=[slug_err or "no GitHub origin"],
            suggested_checks=[],
            fix_command=None,
        )

    repo_res = gh_api_get(f"repos/{repo_slug}")
    if repo_res.status != 200 or not isinstance(repo_res.data, dict):
        err = repo_res.error or f"HTTP {repo_res.status}"
        return RepoReport(
            repo=repo_name,
            slug=repo_slug,
            branch=None,
            status="unknown",
            required_checks=[],
            sources=[],
            allow_auto_merge=None,
            drift=[],
            notes=[f"repo metadata not read ({err})"],
            suggested_checks=[],
            fix_command=None,
        )

    repo_data = repo_res.data
    branch = repo_data.get("default_branch")
    if not isinstance(branch, str) or not branch:
        return RepoReport(
            repo=repo_name,
            slug=repo_slug,
            branch=None,
            status="unknown",
            required_checks=[],
            sources=[],
            allow_auto_merge=None,
            drift=[],
            notes=["missing default_branch"],
            suggested_checks=[],
            fix_command=None,
        )

    raw_auto = repo_data.get("allow_auto_merge")
    auto_merge = raw_auto if isinstance(raw_auto, bool) else None
    perms = repo_data.get("permissions")
    is_admin: bool | None = (
        bool(perms.get("admin")) if isinstance(perms, dict) and "admin" in perms else None
    )

    encoded_branch = urllib.parse.quote(branch, safe="")
    prot_res = gh_api_get(f"repos/{repo_slug}/branches/{encoded_branch}/protection")
    # Only active rules come back: rulesets in "evaluate" or "disabled" enforcement are
    # left out by GitHub, so a dry-run ruleset never counts as coverage. 100 is the page
    # maximum; the default 30 could hide a rule on page 2.
    rules_res = gh_api_get(f"repos/{repo_slug}/rules/branches/{encoded_branch}?per_page=100")

    notes: list[str] = []
    classic_checks: list[str] = []
    classic_state = "unreadable"
    classic_has_rsc = False
    classic_strict = False
    classic_base: dict[str, object] | None = None
    classic_fp_allowed = False
    classic_del_allowed = False

    if prot_res.status == 200:
        if isinstance(prot_res.data, dict):
            classic_state = "protected"
            rsc = prot_res.data.get("required_status_checks")
            classic_has_rsc = isinstance(rsc, dict)
            classic_strict = isinstance(rsc, dict) and rsc.get("strict") is True
            classic_base = _put_protection_base(prot_res.data)
            classic_checks = _classic_checks(prot_res.data)
            fp = prot_res.data.get("allow_force_pushes")
            ad = prot_res.data.get("allow_deletions")
            classic_fp_allowed = bool(fp.get("enabled", False)) if isinstance(fp, dict) else False
            classic_del_allowed = bool(ad.get("enabled", False)) if isinstance(ad, dict) else False
        else:
            notes.append("classic protection returned non-object JSON")
    elif prot_res.status == 404:
        msg = (
            str(prot_res.data.get("message", ""))
            if isinstance(prot_res.data, dict)
            else (prot_res.error or "")
        )
        if is_admin is False:
            notes.append("classic protection not read (needs admin access)")
        elif "branch not protected" not in msg.lower():
            detail = msg or "Not Found"
            notes.append(f"classic protection not read (HTTP 404: {detail})")
        else:
            classic_state = "unprotected"
    else:
        notes.append(f"classic protection not read ({prot_res.error or f'HTTP {prot_res.status}'})")

    ruleset_checks: list[str] = []
    ruleset_state = "unreadable"
    ruleset_blocks_fp = False
    ruleset_blocks_del = False

    if rules_res.status == 200:
        if isinstance(rules_res.data, list):
            ruleset_state = "ok"
            ruleset_checks, ruleset_blocks_fp, ruleset_blocks_del = _ruleset_info(rules_res.data)
        else:
            notes.append("branch rules returned non-list JSON")
    else:
        # A branch with no rules returns 200 []; the branch need not even exist. A 404
        # therefore means the rules could not be read, never that there are none.
        notes.append(f"branch rules not read ({rules_res.error or f'HTTP {rules_res.status}'})")

    required_checks = _dedupe([*classic_checks, *ruleset_checks])
    sources: list[str] = []
    if classic_checks:
        sources.append("classic")
    if ruleset_checks:
        sources.append("ruleset")

    drift: list[str] = []
    has_any_rule = classic_state == "protected" or bool(
        ruleset_checks or ruleset_blocks_fp or ruleset_blocks_del
    )
    if classic_state != "unreadable" and ruleset_state != "unreadable" and has_any_rule:
        fp_blocked = (classic_state == "protected" and not classic_fp_allowed) or ruleset_blocks_fp
        del_blocked = (
            classic_state == "protected" and not classic_del_allowed
        ) or ruleset_blocks_del
        if not fp_blocked:
            drift.append("force-pushes allowed")
        if not del_blocked:
            drift.append("deletions allowed")

    if required_checks:
        return RepoReport(
            repo=repo_name,
            slug=repo_slug,
            branch=branch,
            status="covered",
            required_checks=required_checks,
            sources=sources,
            allow_auto_merge=auto_merge,
            drift=drift,
            notes=notes,
            suggested_checks=[],
            fix_command=None,
        )

    if classic_state == "unreadable" or ruleset_state == "unreadable":
        return RepoReport(
            repo=repo_name,
            slug=repo_slug,
            branch=branch,
            status="unknown",
            required_checks=[],
            sources=[],
            allow_auto_merge=auto_merge,
            drift=drift,
            notes=notes,
            suggested_checks=[],
            fix_command=None,
        )

    suggested_checks, pr_note = recent_pr_checks(repo_slug, branch)
    if pr_note:
        notes.append(pr_note)
    if not suggested_checks:
        notes.append("replace <CI_CHECK_NAME> with the repo's PR check name")
    fix_cmd = build_fix_command(
        repo_slug,
        branch,
        classic_has_rsc=classic_has_rsc,
        classic_strict=classic_strict,
        classic_base=classic_base,
        ci_checks=suggested_checks,
    )
    if classic_state == "protected":
        notes.insert(0, "protection present, 0 required checks")
    else:
        notes.insert(0, "unprotected")

    return RepoReport(
        repo=repo_name,
        slug=repo_slug,
        branch=branch,
        status="not covered",
        required_checks=[],
        sources=[],
        allow_auto_merge=auto_merge,
        drift=drift,
        notes=notes,
        suggested_checks=suggested_checks,
        fix_command=fix_cmd,
    )


def safe_inspect(workspace: Path, repo_name: str) -> RepoReport:
    try:
        return inspect_repo(workspace, repo_name)
    except Exception as exc:  # pragma: no cover - defensive per-repo isolation
        return RepoReport(
            repo=repo_name,
            slug=None,
            branch=None,
            status="unknown",
            required_checks=[],
            sources=[],
            allow_auto_merge=None,
            drift=[],
            notes=[f"{type(exc).__name__}: {str(exc)[:80]}"],
            suggested_checks=[],
            fix_command=None,
        )


def _auto_merge_label(val: bool | None) -> str:
    if val is True:
        return "auto-merge on"
    if val is False:
        return "auto-merge off"
    return "auto-merge unknown"


def format_line(report: RepoReport) -> str:
    target = f"{report.repo} ({report.branch})" if report.branch else report.repo
    am = _auto_merge_label(report.allow_auto_merge)
    if report.status == "covered":
        n = len(report.required_checks)
        noun = "check" if n == 1 else "checks"
        via = "+".join(report.sources)
        extras = [f"{n} required {noun} via {via}", am, *report.notes]
        if report.drift:
            return f"{target}: covered ({'; '.join(extras)}), drift: {', '.join(report.drift)}"
        return f"{target}: covered ({'; '.join(extras)}) ✓"
    if report.status == "not covered":
        meta = [am, *report.notes, *report.drift]
        fix = f" → `{report.fix_command}`" if report.fix_command else ""
        return f"{target}: not covered: no required checks ({'; '.join(meta)}){fix}"
    meta = [*report.notes, *(report.drift if report.drift else [])]
    if report.allow_auto_merge is not None:
        meta.append(am)
    return f"{target}: unknown ({'; '.join(meta)})"


def _cell(value: str) -> str:
    return " ".join(value.splitlines()).replace("|", "\\|")


def format_table(reports: list[RepoReport]) -> str:
    lines = [
        "| Repo | Branch | Status | Required checks | Source | Auto-merge | Notes |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    fixes: list[str] = []
    for r in reports:
        branch = _cell(r.branch or "-")
        checks = _cell(", ".join(r.required_checks) if r.required_checks else "-")
        source = "+".join(r.sources) if r.sources else "-"
        am = "on" if r.allow_auto_merge is True else "off" if r.allow_auto_merge is False else "-"
        details = _cell("; ".join([*r.notes, *r.drift]) or "-")
        lines.append(
            f"| {_cell(r.repo)} | {branch} | {r.status} | {checks} | {source} | {am} | {details} |"
        )
        if r.fix_command:
            target = f"{r.repo} ({r.branch or '-'})"
            fixes.append(f"- {target}: `{r.fix_command}`")
    if fixes:
        lines.append("")
        lines.append("Suggested fixes:")
        lines.extend(fixes)
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--table", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("rest", nargs="*")
    ns = parser.parse_args(argv)
    if ns.help or len(ns.rest) < 2:
        print((__doc__ or "").strip())
        return 0
    workspace = Path(ns.rest[0]).expanduser()
    repos = ns.rest[1:]
    with ThreadPoolExecutor(max_workers=min(8, len(repos))) as pool:
        reports = list(pool.map(lambda r: safe_inspect(workspace, r), repos))
    if ns.as_json:
        print(json.dumps([asdict(r) for r in reports], indent=2))
    elif ns.table:
        print(format_table(reports))
    else:
        for report in reports:
            print(format_line(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
