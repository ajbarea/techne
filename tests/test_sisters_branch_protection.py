"""Tests for techne:sisters' default-branch required checks audit (check 8).

Each case builds a local git repo and a fake `gh` serving recorded GitHub REST API
responses (classic branch protection, rulesets, pulls, and check-runs) so no test
reaches the network.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "techne" / "skills" / "sisters" / "scripts" / "branch_protection.py"
FIXTURES = ROOT / "tests" / "fixtures" / "sisters"

HTTP_REASON = {
    200: "OK",
    403: "Forbidden",
    404: "Not Found",
    500: "Internal Server Error",
    503: "Service Unavailable",
}

FAKE_GH = """\
import json
import sys
from pathlib import Path

routes = json.loads(Path({routes!r}).read_text())
log = Path({log!r})
args = sys.argv[1:]
with log.open("a") as fh:
    fh.write(json.dumps(args) + "\\n")

# Expect `gh api -i <endpoint>`
endpoint = args[-1]
entry = routes[endpoint]
status = entry[0]
body = entry[1]
raw_mode = len(entry) > 2 and entry[2] == "raw"
reason = {reasons!r}.get(str(status), "Status")
if raw_mode:
    sys.stdout.write(str(body))
    if status >= 400:
        sys.stderr.write(f"gh: {{reason}} (HTTP {{status}})\\n")
        sys.exit(1)
else:
    sys.stdout.write(
        f"HTTP/2.0 {{status}} {{reason}}\\r\\nContent-Type: application/json\\r\\n\\r\\n"
    )
    if body is not None:
        sys.stdout.write(json.dumps(body))
    if status >= 400:
        msg = body.get("message", reason) if isinstance(body, dict) else reason
        sys.stderr.write(f"gh: {{msg}} (HTTP {{status}})\\n")
        sys.exit(1)
"""


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def fixture_dict(name: str) -> dict[str, Any]:
    data = fixture(name)
    assert isinstance(data, dict)
    return data


def make_repo(tmp_path: Path, name: str = "demo", owner: str = "aj") -> Path:
    root = tmp_path / "ws" / name
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", f"git@github.com:{owner}/{name}.git"],
        check=True,
    )
    return root


def run_check(
    tmp_path: Path,
    repos: list[Path],
    routes: dict[str, tuple[Any, ...]],
    *flags: str,
) -> tuple[str, list[list[str]]]:
    routes_file = tmp_path / "routes.json"
    log_file = tmp_path / "gh-calls.jsonl"
    routes_file.write_text(json.dumps(routes))
    if log_file.exists():
        log_file.unlink()
    fake = tmp_path / "gh"
    fake.write_text(
        f"#!{sys.executable}\n"
        + FAKE_GH.format(
            routes=str(routes_file),
            log=str(log_file),
            reasons={str(k): v for k, v in HTTP_REASON.items()},
        )
    )
    fake.chmod(0o755)
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *flags, str(repos[0].parent), *(r.name for r in repos)],
        capture_output=True,
        text=True,
        env={**os.environ, "TECHNE_GH": str(fake)},
        check=True,
    )
    calls = (
        [json.loads(line) for line in log_file.read_text().splitlines()]
        if log_file.exists()
        else []
    )
    return proc.stdout.strip(), calls


def _pulls(branch: str = "main", sha: str = "abc1234") -> list[dict]:
    return [{"number": 12, "base": {"ref": branch}, "head": {"sha": sha}}]


def test_classic_protection_with_checks_is_covered(tmp_path):
    repo = make_repo(tmp_path, "demo")
    out, calls = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, fixture("classic_protection.json")),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
        },
    )
    assert out == "demo (main): covered (1 required check via classic; auto-merge on) ✓"
    assert not any("check-runs" in c[-1] for c in calls)


def test_ruleset_with_required_status_checks_is_covered(tmp_path):
    repo = make_repo(tmp_path, "demo")
    out, calls = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (
                404,
                {"message": "Branch not protected", "status": "404"},
            ),
            "repos/aj/demo/rules/branches/main?per_page=100": (
                200,
                fixture("ruleset_protection.json"),
            ),
        },
    )
    assert out == "demo (main): covered (2 required checks via ruleset; auto-merge on) ✓"
    assert not any("check-runs" in c[-1] for c in calls)


def test_404_on_both_is_not_covered_and_suggests_pr_checks(tmp_path):
    repo = make_repo(tmp_path, "talks")
    meta = {**fixture_dict("repo_admin.json"), "allow_auto_merge": False}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/talks": (200, meta),
            "repos/aj/talks/branches/main/protection": (
                404,
                {"message": "Branch not protected", "status": "404"},
            ),
            "repos/aj/talks/rules/branches/main?per_page=100": (200, []),
            "repos/aj/talks/pulls?state=all&sort=updated&direction=desc&per_page=10": (
                200,
                _pulls("main", "deadbeef"),
            ),
            "repos/aj/talks/commits/deadbeef/check-runs?per_page=100": (
                200,
                fixture("pr_check_runs.json"),
            ),
        },
    )
    assert "talks (main): not covered: no required checks" in out
    assert "auto-merge off; unprotected" in out
    assert "gh api -X PUT repos/aj/talks/branches/main/protection --input -" in out
    assert '{"context":"check"}' in out
    assert "deploy" not in out
    assert "GitGuardian" not in out


def test_protection_present_with_zero_contexts_is_not_covered(tmp_path):
    repo = make_repo(tmp_path, "demo")
    prot = fixture_dict("classic_protection.json")
    prot["required_status_checks"] = {"strict": False, "contexts": [], "checks": []}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, prot),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
            "repos/aj/demo/pulls?state=all&sort=updated&direction=desc&per_page=10": (
                200,
                _pulls(),
            ),
            "repos/aj/demo/commits/abc1234/check-runs?per_page=100": (
                200,
                fixture("pr_check_runs.json"),
            ),
        },
    )
    assert "demo (main): not covered: no required checks" in out
    assert "protection present, 0 required checks" in out
    assert (
        "gh api -X PATCH repos/aj/demo/branches/main/protection/required_status_checks --input -"
        in out
    )
    assert '{"context":"check"}' in out


def test_protection_with_null_required_status_checks_is_not_covered(tmp_path):
    repo = make_repo(tmp_path, "demo")
    prot = fixture_dict("classic_protection.json")
    prot["required_status_checks"] = None
    prot["enforce_admins"] = {"enabled": True}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, prot),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
            "repos/aj/demo/pulls?state=all&sort=updated&direction=desc&per_page=10": (200, []),
        },
    )
    assert "demo (main): not covered" in out
    assert "no recent PRs into main" in out
    assert "gh api -X PUT repos/aj/demo/branches/main/protection --input -" in out
    assert '"enforce_admins":true' in out
    assert "<CI_CHECK_NAME>" in out


@pytest.mark.parametrize("code", [403, 500, 503])
def test_api_error_is_unknown_never_covered(tmp_path, code):
    repo = make_repo(tmp_path, "demo")
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (code, {"message": "API failure"}),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
        },
    )
    assert out.startswith("demo (main): unknown (")
    assert "covered" not in out


@pytest.mark.parametrize("code", [403, 500])
def test_ruleset_api_error_without_classic_is_unknown(tmp_path, code):
    repo = make_repo(tmp_path, "demo")
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (
                404,
                {"message": "Branch not protected", "status": "404"},
            ),
            "repos/aj/demo/rules/branches/main?per_page=100": (
                code,
                {"message": "Ruleset failure"},
            ),
        },
    )
    assert out.startswith("demo (main): unknown (")
    assert "covered" not in out


def test_repo_endpoint_error_is_unknown(tmp_path):
    repo = make_repo(tmp_path, "demo")
    out, _ = run_check(
        tmp_path,
        [repo],
        {"repos/aj/demo": (403, {"message": "Resource not accessible"})},
    )
    assert out.startswith("demo: unknown (repo metadata not read")
    assert "covered" not in out


def test_non_admin_404_on_classic_with_empty_rules_is_unknown(tmp_path):
    """GitHub returns 404 'Not Found' on /protection without admin access, even when protected."""
    repo = make_repo(tmp_path, "demo")
    meta = {**fixture_dict("repo_admin.json"), "permissions": {"admin": False, "pull": True}}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, meta),
            "repos/aj/demo/branches/main/protection": (404, {"message": "Not Found"}),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
        },
    )
    assert "demo (main): unknown (classic protection not read (needs admin access)" in out
    assert "covered" not in out


def test_non_admin_still_reports_covered_when_ruleset_requires_checks(tmp_path):
    repo = make_repo(tmp_path, "demo")
    meta = {**fixture_dict("repo_admin.json"), "permissions": {"admin": False, "pull": True}}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, meta),
            "repos/aj/demo/branches/main/protection": (404, {"message": "Not Found"}),
            "repos/aj/demo/rules/branches/main?per_page=100": (
                200,
                fixture("ruleset_protection.json"),
            ),
        },
    )
    assert "demo (main): covered (2 required checks via ruleset; auto-merge on;" in out


def test_non_main_default_branch_with_slash_is_url_encoded(tmp_path):
    repo = make_repo(tmp_path, "demo")
    meta = {**fixture_dict("repo_admin.json"), "default_branch": "release/v1"}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, meta),
            "repos/aj/demo/branches/release%2Fv1/protection": (
                200,
                fixture("classic_protection.json"),
            ),
            "repos/aj/demo/rules/branches/release%2Fv1?per_page=100": (200, []),
        },
    )
    assert out == "demo (release/v1): covered (1 required check via classic; auto-merge on) ✓"


def test_force_push_and_deletion_allowed_reported_as_drift(tmp_path):
    repo = make_repo(tmp_path, "demo")
    prot = fixture_dict("classic_protection.json")
    prot["allow_force_pushes"] = {"enabled": True}
    prot["allow_deletions"] = {"enabled": True}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, prot),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
        },
    )
    assert (
        out == "demo (main): covered (1 required check via classic; auto-merge on), "
        "drift: force-pushes allowed, deletions allowed"
    )


def test_ruleset_with_empty_required_checks_is_not_covered(tmp_path):
    repo = make_repo(tmp_path, "demo")
    rules = [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {"type": "required_status_checks", "parameters": {"required_status_checks": []}},
    ]
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (
                404,
                {"message": "Branch not protected", "status": "404"},
            ),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, rules),
            "repos/aj/demo/pulls?state=all&sort=updated&direction=desc&per_page=10": (
                500,
                {"message": "Server Error"},
            ),
        },
    )
    assert "demo (main): not covered: no required checks" in out
    assert "recent PRs not read" in out
    assert "<CI_CHECK_NAME>" in out


def test_table_and_json_formats_and_broken_repo_isolation(tmp_path):
    good = make_repo(tmp_path, "good")
    missing = tmp_path / "ws" / "missing"
    missing.mkdir(parents=True)
    routes = {
        "repos/aj/good": (200, fixture("repo_admin.json")),
        "repos/aj/good/branches/main/protection": (200, fixture("classic_protection.json")),
        "repos/aj/good/rules/branches/main?per_page=100": (200, []),
    }
    table_out, _ = run_check(tmp_path, [good, missing], routes, "--table")
    assert "| Repo | Branch | Status |" in table_out
    assert "| good | main | covered | validate | classic | on | - |" in table_out
    assert "| missing | - | unknown | - | - | - |" in table_out

    json_out, _ = run_check(tmp_path, [good, missing], routes, "--json")
    parsed = json.loads(json_out)
    assert [row["status"] for row in parsed] == ["covered", "unknown"]


def test_slug_ignores_inherited_git_dir(tmp_path, monkeypatch):
    from conftest import _load

    mod = _load("techne_sisters_branch_protection", SCRIPT)
    sister = make_repo(tmp_path, "sister", owner="aj")
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    subprocess.run(
        ["git", "-C", str(other), "remote", "add", "origin", "git@github.com:aj/decoy.git"],
        check=True,
    )
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert mod.slug(sister) == ("aj/sister", None)


def test_missing_permissions_with_404_not_found_is_unknown(tmp_path):
    repo = make_repo(tmp_path, "demo")
    meta = {k: v for k, v in fixture_dict("repo_admin.json").items() if k != "permissions"}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, meta),
            "repos/aj/demo/branches/main/protection": (404, {"message": "Not Found"}),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
        },
    )
    assert "demo (main): unknown (classic protection not read (HTTP 404: Not Found)" in out
    assert "covered" not in out


def test_classic_contexts_only_and_combined_sources(tmp_path):
    repo = make_repo(tmp_path, "demo")
    prot = fixture_dict("classic_protection.json")
    prot["required_status_checks"] = {"strict": False, "contexts": ["lint"]}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, prot),
            "repos/aj/demo/rules/branches/main?per_page=100": (
                200,
                fixture("ruleset_protection.json"),
            ),
        },
    )
    assert out == "demo (main): covered (3 required checks via classic+ruleset; auto-merge on) ✓"


def test_empty_default_branch_and_invalid_json_are_unknown(tmp_path):
    repo = make_repo(tmp_path, "demo")
    meta_empty = {**fixture_dict("repo_admin.json"), "default_branch": ""}
    out1, _ = run_check(tmp_path, [repo], {"repos/aj/demo": (200, meta_empty)})
    assert out1 == "demo: unknown (missing default_branch)"

    out2, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (
                502,
                "HTTP/2.0 502 Bad Gateway\r\n\r\n<html>bad gateway</html>",
                "raw",
            ),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, "not-a-list"),
        },
    )
    assert out2.startswith("demo (main): unknown (")
    assert "invalid JSON" in out2
    assert "non-list JSON" in out2
    assert "covered" not in out2


def test_non_http_stderr_fallback_is_unknown(tmp_path):
    repo = make_repo(tmp_path, "demo")
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (500, "", "raw"),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
        },
    )
    assert out.startswith("demo (main): unknown (classic protection not read (")
    assert "covered" not in out


PULLS10 = "repos/aj/demo/pulls?state=all&sort=updated&direction=desc&per_page=10"
UNPROTECTED = (404, {"message": "Branch not protected", "status": "404"})


def _runs(*names: str) -> dict:
    return {
        "check_runs": [
            {"name": n, "conclusion": "success", "app": {"slug": "github-actions"}} for n in names
        ]
    }


def test_rules_404_is_unknown_not_no_rules(tmp_path):
    # GET rules/branches returns 200 [] when no rule applies (the branch need not exist),
    # so a 404 means the rules could not be read: a ruleset may still require checks.
    repo = make_repo(tmp_path, "demo")
    out, calls = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": UNPROTECTED,
            "repos/aj/demo/rules/branches/main?per_page=100": (404, {"message": "Not Found"}),
        },
    )
    assert out.startswith("demo (main): unknown (")
    assert "branch rules not read" in out
    assert "gh api -X" not in out
    assert not any("pulls" in c[-1] for c in calls)


def test_put_fix_keeps_every_existing_classic_setting(tmp_path):
    # PUT resets each optional field it is not sent, so the printed fix must carry them.
    repo = make_repo(tmp_path, "demo")
    prot = fixture_dict("classic_protection.json")
    prot["required_status_checks"] = None
    prot["required_linear_history"] = {"enabled": True}
    prot["required_conversation_resolution"] = {"enabled": True}
    prot["lock_branch"] = {"enabled": False}
    prot["required_pull_request_reviews"] = {
        "required_approving_review_count": 1,
        "dismissal_restrictions": {"users": [{"login": "ben"}], "teams": [], "apps": []},
        "bypass_pull_request_allowances": {"users": [], "teams": [{"slug": "core"}], "apps": []},
    }
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, prot),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
            PULLS10: (200, _pulls()),
            "repos/aj/demo/commits/abc1234/check-runs?per_page=100": (200, _runs("ci")),
        },
        "--json",
    )
    cmd = json.loads(out)[0]["fix_command"]
    body = json.loads(cmd.split("'")[3])
    assert body["required_linear_history"] is True
    assert body["required_conversation_resolution"] is True
    assert body["lock_branch"] is False
    reviews = body["required_pull_request_reviews"]
    assert reviews["dismissal_restrictions"] == {"users": ["ben"], "teams": [], "apps": []}
    assert reviews["bypass_pull_request_allowances"]["teams"] == ["core"]
    assert body["required_status_checks"]["checks"] == [{"context": "ci"}]


def test_patch_fix_keeps_strict(tmp_path):
    repo = make_repo(tmp_path, "demo")
    prot = fixture_dict("classic_protection.json")
    prot["required_status_checks"] = {"strict": True, "contexts": [], "checks": []}
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": (200, prot),
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
            PULLS10: (200, _pulls()),
            "repos/aj/demo/commits/abc1234/check-runs?per_page=100": (200, _runs("ci")),
        },
    )
    assert '{"strict":true,"checks":[{"context":"ci"}]}' in out


def test_prs_into_other_branches_are_never_suggested(tmp_path):
    repo = make_repo(tmp_path, "demo")
    out, calls = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": UNPROTECTED,
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
            PULLS10: (200, _pulls("release", "rel1")),
        },
    )
    assert "not covered" in out
    assert "no recent PRs into main" in out
    assert "<CI_CHECK_NAME>" in out
    assert not any("check-runs" in c[-1] for c in calls)


def test_one_off_jobs_are_not_suggested(tmp_path):
    # Only checks every recent PR ran: a Dependabot-only auto-merge job would block others.
    repo = make_repo(tmp_path, "demo")
    pulls = [*_pulls("main", "aaa"), *_pulls("main", "bbb")]
    out, _ = run_check(
        tmp_path,
        [repo],
        {
            "repos/aj/demo": (200, fixture("repo_admin.json")),
            "repos/aj/demo/branches/main/protection": UNPROTECTED,
            "repos/aj/demo/rules/branches/main?per_page=100": (200, []),
            PULLS10: (200, pulls),
            "repos/aj/demo/commits/aaa/check-runs?per_page=100": (
                200,
                _runs("lint", "auto-merge", "test"),
            ),
            "repos/aj/demo/commits/bbb/check-runs?per_page=100": (200, _runs("test", "lint")),
        },
        "--json",
    )
    report = json.loads(out)[0]
    assert report["suggested_checks"] == ["lint", "test"]
