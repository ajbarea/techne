"""docs-site sync_shared.py: where each shared file lands, and what --check reports."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / "plugins" / "techne" / "skills" / "docs-site"
SYNC = SKILL / "scripts" / "sync_shared.py"
SHARED = SKILL / "templates" / "shared"


def run(*args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, SYNC, *map(str, args)], capture_output=True, text=True, check=False
    )


# The [project] lines a Mermaid site needs to load the figure stylesheet and script.
FIGURE_LINES = (
    'extra_css = ["stylesheets/figures.css"]\n'
    'extra_javascript = ["javascripts/reveal.js", "javascripts/figures.js"]\n'
)
# The theme fonts shared.css's fallback faces are matched to, as [project] dotted keys.
FONT_LINES = 'theme.font.text = "Inter"\ntheme.font.code = "JetBrains Mono"\n'


def site(tmp_path: Path, *, unit: bool = True, pytest: bool = True, prune: bool = False) -> Path:
    repo = tmp_path / "site"
    (repo / "docs").mkdir(parents=True)
    workflow = repo / ".github" / "workflows" / "docs.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n"
        "  docs:\n"
        "    steps:\n"
        "      - name: Build Documentation\n"
        "        run: uv run python -m zensical build --clean\n"
        "      - name: Prune Mermaid cache\n"
        "        run: python3 docs_hooks/prune_cache.py\n"
    )
    nav = '[project]\nnav = [{ "Home" = "index.md" }]\n'
    (repo / "zensical.toml").write_text(
        nav + FIGURE_LINES + FONT_LINES + 'theme.custom_dir = "overrides"\n'
    )
    (repo / "tests" / "unit" if unit else repo / "tests").mkdir(parents=True)
    (repo / "pyproject.toml").write_text(
        '[dependency-groups]\ndev = ["pytest"]\n' if pytest else ""
    )
    if prune:
        (repo / "scripts").mkdir()
        (repo / "scripts" / "prune_site.py").write_text("")
    return repo


def test_sync_writes_every_shared_file_where_the_site_expects_it(tmp_path: Path) -> None:
    repo = site(tmp_path)
    assert run(repo).returncode == 0
    for rel in (
        "overrides/main.html",
        "overrides/partials/copyright.html",
        "docs/javascripts/reveal.js",
        "docs/javascripts/shared.js",
        "docs/stylesheets/shared.css",
    ):
        assert (repo / rel).read_bytes() == (SHARED / rel).read_bytes()
    assert (repo / "tests/unit/test_docs_nav.py").read_bytes() == (
        SHARED / "tests/test_docs_nav.py"
    ).read_bytes()
    assert not (repo / "tests/test_docs_nav.py").exists()


def test_nav_test_goes_to_tests_without_a_unit_dir(tmp_path: Path) -> None:
    repo = site(tmp_path, unit=False)
    run(repo)
    assert (repo / "tests/test_docs_nav.py").is_file()


def test_a_leftover_folder_git_does_not_track_is_no_unit_suite(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "tests/test_app.py").write_text("")
    (repo / "tests/unit/__pycache__").mkdir()
    (repo / "tests/unit/__pycache__/test_old.pyc").write_text("")
    (repo / ".gitignore").write_text("__pycache__/\n")
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    run(repo)
    assert (repo / "tests/test_docs_nav.py").is_file()
    assert not (repo / "tests/unit/test_docs_nav.py").exists()
    assert run("--check", repo).returncode == 0

    # A real unit suite, staged or not, still gets it, and its absence is still reported.
    (repo / "tests/unit/test_app.py").write_text("")
    missing = run("--check", repo)
    assert missing.returncode == 1
    assert "tests/unit/test_docs_nav.py missing" in missing.stdout


def test_a_leftover_tests_folder_is_no_suite(tmp_path: Path) -> None:
    repo = site(tmp_path)
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    (repo / ".gitignore").write_text("*.pyc\n")
    (repo / "tests/unit/old.pyc").write_text("")
    run(repo)
    assert not list(repo.glob("tests/**/test_docs_nav.py"))
    assert run("--check", repo).returncode == 0


def test_nav_test_is_skipped_where_it_cannot_run_or_is_not_needed(tmp_path: Path) -> None:
    no_pytest = site(tmp_path / "a", pytest=False)
    pruned = site(tmp_path / "b", prune=True)
    run(no_pytest, pruned)
    assert not list(no_pytest.glob("tests/**/test_docs_nav.py"))
    assert not list(pruned.glob("tests/**/test_docs_nav.py"))
    assert (pruned / "overrides/main.html").is_file()


def test_check_reports_drift_and_writes_nothing(tmp_path: Path) -> None:
    repo = site(tmp_path)
    missing = run("--check", repo)
    assert missing.returncode == 1
    assert "overrides/main.html missing" in missing.stdout
    assert not (repo / "overrides").exists()

    run(repo)
    assert run("--check", repo).returncode == 0

    (repo / "docs/javascripts/reveal.js").write_text("// edited in the site\n")
    drifted = run("--check", repo)
    assert drifted.returncode == 1
    assert "docs/javascripts/reveal.js differs" in drifted.stdout
    assert (repo / "docs/javascripts/reveal.js").read_text() == "// edited in the site\n"


def test_check_reports_shared_overrides_that_zensical_does_not_load(tmp_path: Path) -> None:
    repo = site(tmp_path)
    run(repo)
    assert run("--check", repo).returncode == 0

    toml = repo / "zensical.toml"
    good = toml.read_text()
    toml.write_text(
        good.replace('theme.custom_dir = "overrides"', '# theme.custom_dir = "overrides"')
    )
    result = run("--check", repo)
    assert result.returncode == 1
    assert "overrides/main.html is unused" in result.stdout
    assert 'zensical.toml does not set custom_dir = "overrides"' in result.stdout

    toml.write_text(good)
    assert run("--check", repo).returncode == 0


def test_check_reports_reveal_when_extra_javascript_does_not_load_it(tmp_path: Path) -> None:
    repo = site(tmp_path)
    run(repo)
    assert run("--check", repo).returncode == 0

    toml = repo / "zensical.toml"
    good = toml.read_text()
    toml.write_text(
        good.replace(
            'extra_javascript = ["javascripts/reveal.js", "javascripts/figures.js"]',
            'extra_javascript = ["javascripts/figures.js"]',
        ).replace(
            'extra_javascript = ["javascripts/reveal.js"]',
            'extra_javascript = ["javascripts/other.js"]',
        )
    )
    result = run("--check", repo)
    assert result.returncode == 1
    assert "docs/javascripts/reveal.js is unused" in result.stdout
    assert '"javascripts/reveal.js" in extra_javascript' in result.stdout

    toml.write_text(good)
    assert run("--check", repo).returncode == 0


def test_settings_that_cannot_be_read_are_not_reported_as_unused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("```mermaid\ngraph LR\n  A --> B\n```\n")
    with (repo / "zensical.toml").open("a") as toml:
        toml.write(FORMAT_LINE)
    run(repo)
    # Python 3.10 has no tomllib: a module of that name that cannot be imported stands in for it.
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "tomllib.py").write_text('raise ModuleNotFoundError("tomllib")\n')
    monkeypatch.setenv("PYTHONPATH", str(shim))
    result = run("--check", repo)
    assert "is unused" not in result.stdout
    assert "does not point the mermaid fence" not in result.stdout
    assert result.returncode == 0
    monkeypatch.delenv("PYTHONPATH")

    with (repo / "zensical.toml").open("a") as toml:
        toml.write("broken = [\n")
    assert "is unused" not in run("--check", repo).stdout


def test_check_reports_mermaid_prune_when_the_docs_workflow_lacks_it(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("```mermaid\ngraph LR\n  A --> B\n```\n")
    with (repo / "zensical.toml").open("a") as toml:
        toml.write(FORMAT_LINE)
    run(repo)
    assert run("--check", repo).returncode == 0

    workflow = repo / ".github" / "workflows" / "docs.yml"
    workflow.write_text(
        "jobs:\n"
        "  docs:\n"
        "    steps:\n"
        "      - name: Build Documentation\n"
        "        run: uv run python -m zensical build --clean\n"
    )
    result = run("--check", repo)
    assert result.returncode == 1
    assert "docs.yml has no prune step" in result.stdout

    workflow.unlink()
    result = run("--check", repo)
    assert result.returncode == 1
    assert "no docs workflow was found" in result.stdout


def test_a_repo_without_zensical_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    result = run("--check", tmp_path / "plain")
    assert result.returncode == 0
    assert "no zensical.toml" in result.stdout


def test_a_sites_own_version_is_refused_unless_forced(tmp_path: Path) -> None:
    repo = site(tmp_path)
    own = repo / "overrides" / "main.html"
    own.parent.mkdir(parents=True)
    own.write_text("{% extends 'base.html' %}{# the site's own #}\n")
    refused = run(repo)
    assert refused.returncode == 1
    assert "overrides/main.html is the site's own version, refused" in refused.stdout
    assert "the site's own" in own.read_text()
    assert (repo / "docs/javascripts/reveal.js").is_file()

    assert run("--force", repo).returncode == 0
    assert own.read_bytes() == (SHARED / "overrides/main.html").read_bytes()


def test_an_older_synced_copy_is_updated_without_force(tmp_path: Path) -> None:
    repo = site(tmp_path)
    run(repo)
    old = repo / "docs/javascripts/reveal.js"
    old.write_text("// Shared; the canonical copy is in techne. An older version.\n")
    assert run(repo).returncode == 0
    assert old.read_bytes() == (SHARED / "docs/javascripts/reveal.js").read_bytes()


def test_a_symlinked_destination_is_refused(tmp_path: Path) -> None:
    repo = site(tmp_path / "repo")
    outside = tmp_path / "outside.js"
    outside.write_text("// not the site's\n")
    link = repo / "docs/javascripts/reveal.js"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    result = run("--force", repo)
    assert result.returncode == 1
    assert "reveal.js is a symlink, refused" in result.stdout
    assert outside.read_text() == "// not the site's\n"


def test_only_the_shared_files_are_synced(tmp_path: Path) -> None:
    stray = SHARED / "overrides" / "stray.txt"
    stray.write_text("left behind\n")
    try:
        repo = site(tmp_path)
        run(repo)
        assert not (repo / "overrides" / "stray.txt").exists()
    finally:
        stray.unlink()


def test_nav_test_ignores_generated_pages_in_the_nav(tmp_path: Path) -> None:
    repo = tmp_path / "site"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "index.md").write_text("# Home\n")
    (repo / "zensical.toml").write_text(
        '[project]\nnav = [{ "Home" = "index.md" }, { "Explorer" = "explorer/index.html" },'
        ' { "Repo" = "https://github.com/x/y" }]\n'
    )
    (repo / "tests").mkdir()
    shutil.copyfile(SHARED / "tests/test_docs_nav.py", repo / "tests/test_docs_nav.py")
    ok = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", repo / "tests"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stdout
    (repo / "docs" / "notes.md").write_text("# Notes\n")
    stray = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", repo / "tests"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert stray.returncode == 1
    assert "notes.md" in stray.stdout


def test_this_repos_own_site_matches_the_shared_files() -> None:
    """techne's docs site is a sister too: an edit to the canonical copy needs a sync here."""
    result = run("--check", SKILL.parents[3])
    assert result.returncode == 0, result.stdout


HOOK_FILES = (
    "docs_hooks/mermaid_svg.py",
    "docs_hooks/prune_cache.py",
    "docs_hooks/mermaid.css",
    "docs_hooks/render.mjs",
    "docs_hooks/package.json",
    "docs_hooks/package-lock.json",
    "docs/stylesheets/figures.css",
    "docs/javascripts/figures.js",
)
FORMAT_LINE = (
    '[project.markdown_extensions.pymdownx.superfences]\ncustom_fences = [{ name = "mermaid",'
    ' class = "mermaid", format = "docs_hooks.mermaid_svg.fence" }]\n'
)


def test_the_mermaid_renderer_goes_only_to_a_site_with_a_diagram(tmp_path: Path) -> None:
    repo = site(tmp_path)
    assert run(repo).returncode == 0
    assert not (repo / "docs_hooks").exists()
    (repo / "docs" / "flow.md").write_text("# Flow\n\n```mermaid\ngraph LR\n  A --> B\n```\n")
    result = run(repo)
    for rel in HOOK_FILES:
        assert (repo / rel).read_bytes() == (SHARED / rel).read_bytes()
    # Synced, but zensical.toml still leaves the fence to the browser.
    assert result.returncode == 1
    assert "does not point the mermaid fence" in result.stdout
    with (repo / "zensical.toml").open("a") as toml:
        toml.write(FORMAT_LINE)
    assert run("--check", repo).returncode == 0


def test_check_reports_a_ruff_config_that_lints_the_synced_renderer(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("```mermaid\ngraph LR\n  A --> B\n```\n")
    with (repo / "zensical.toml").open("a") as toml:
        toml.write(FORMAT_LINE)
    run(repo)
    pyproject = repo / "pyproject.toml"
    # No ruff config: nothing to report.
    assert run("--check", repo).returncode == 0
    pyproject.write_text(pyproject.read_text() + "[tool.ruff]\nline-length = 100\n")
    result = run("--check", repo)
    assert result.returncode == 1
    assert "pyproject.toml lints docs_hooks/" in result.stdout
    pyproject.write_text(pyproject.read_text() + 'extend-exclude = ["docs_hooks"]\n')
    assert run("--check", repo).returncode == 0
    # ruff.toml outranks pyproject.toml, so its exclude list is the one that counts.
    (repo / "ruff.toml").write_text('exclude = ["build"]\n')
    assert "ruff.toml lints docs_hooks/" in run("--check", repo).stdout
    # A pattern naming another folder does not exclude this one.
    (repo / "ruff.toml").write_text('extend-exclude = ["docs_hooks_old"]\n')
    assert "ruff.toml lints docs_hooks/" in run("--check", repo).stdout
    for pattern in ("./docs_hooks/", "**/docs_hooks", "docs_hooks/**", "docs_hooks/*"):
        (repo / "ruff.toml").write_text(f'extend-exclude = ["{pattern}"]\n')
        assert run("--check", repo).returncode == 0, pattern
    # A config ruff cannot read is reported, not passed.
    (repo / "ruff.toml").write_text("exclude = [\n")
    assert "ruff.toml (does not parse) lints docs_hooks/" in run("--check", repo).stdout


def test_check_reports_a_mermaid_site_that_does_not_load_the_figure_files(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("```mermaid\ngraph LR\n  A --> B\n```\n")
    (repo / "zensical.toml").write_text(
        '[project]\nextra_css = ["stylesheets/extra.css"]\n' + FONT_LINES + FORMAT_LINE
    )
    run(repo)
    result = run("--check", repo)
    assert result.returncode == 1
    assert 'does not list extra_css entry "stylesheets/figures.css"' in result.stdout
    assert 'does not list extra_javascript entry "javascripts/figures.js"' in result.stdout
    (repo / "zensical.toml").write_text(
        '[project]\nextra_css = ["stylesheets/extra.css", "stylesheets/figures.css"]\n'
        'extra_javascript = ["javascripts/reveal.js", "javascripts/figures.js"]\n'
        + FONT_LINES
        + 'theme.custom_dir = "overrides"\n'
        + FORMAT_LINE
    )
    assert run("--check", repo).returncode == 0


def test_a_site_without_a_diagram_gets_no_figure_files(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "zensical.toml").write_text(
        "[project]\nnav = []\n"
        'extra_javascript = ["javascripts/reveal.js"]\n'
        + FONT_LINES
        + 'theme.custom_dir = "overrides"\n'
    )
    assert run(repo).returncode == 0
    assert not (repo / "docs" / "stylesheets" / "figures.css").exists()
    assert not (repo / "docs" / "javascripts" / "figures.js").exists()


def test_a_site_without_a_diagram_is_not_asked_to_exclude_the_renderer(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "ruff.toml").write_text("line-length = 100\n")
    run(repo)
    assert run("--check", repo).returncode == 0


def test_a_tilde_fence_counts_as_a_diagram(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("~~~ mermaid\ngraph LR\n  A --> B\n~~~\n")
    run(repo)
    assert (repo / "docs_hooks" / "mermaid_svg.py").is_file()


def test_an_older_synced_lockfile_is_updated_but_a_sites_own_is_refused(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "zensical.toml").write_text(
        "[project]\nnav = []\n"
        + FIGURE_LINES
        + FONT_LINES
        + 'theme.custom_dir = "overrides"\n'
        + FORMAT_LINE
    )
    run(repo)
    lock = repo / "docs_hooks" / "package-lock.json"
    lock.write_text('{"name": "docs-hooks", "lockfileVersion": 3}\n')
    assert run(repo).returncode == 0
    assert lock.read_bytes() == (SHARED / "docs_hooks/package-lock.json").read_bytes()
    lock.write_text('{"name": "my-site", "lockfileVersion": 3}\n')
    result = run(repo)
    assert result.returncode == 1
    assert "package-lock.json is the site's own version, refused" in result.stdout


def test_the_markdown_extensions_template_is_zensicals_defaults_plus_the_renderer() -> None:
    """Naming one extension replaces Zensical's list, so the template restates it exactly."""
    import tomllib

    from zensical.config import DEFAULT_MARKDOWN_EXTENSIONS

    template = tomllib.loads((SKILL / "templates" / "markdown_extensions.toml").read_text())
    restated = template["project"]["markdown_extensions"]
    flat = {k: v for k, v in restated.items() if k != "pymdownx"}
    flat |= {f"pymdownx.{k}": v for k, v in restated["pymdownx"].items()}
    assert list(flat) == list(DEFAULT_MARKDOWN_EXTENSIONS)
    for name, config in DEFAULT_MARKDOWN_EXTENSIONS.items():
        if name == "pymdownx.emoji":
            assert flat[name] == {
                "emoji_generator": "zensical.extensions.emoji.to_svg",
                "emoji_index": "zensical.extensions.emoji.twemoji",
            }
            assert config["emoji_generator"].__module__ == "zensical.extensions.emoji"
        elif name == "pymdownx.superfences":
            assert flat[name] == {
                "custom_fences": [
                    {
                        "name": "mermaid",
                        "class": "mermaid",
                        "format": "docs_hooks.mermaid_svg.fence",
                    }
                ]
            }
            assert config == {"custom_fences": [{"name": "mermaid", "class": "mermaid"}]}
        else:
            assert flat[name] == config, name


def test_the_shared_site_test_requires_build_time_mermaid(tmp_path: Path) -> None:
    repo = tmp_path / "site"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "index.md").write_text("# Home\n\n```mermaid\ngraph LR\n  A --> B\n```\n")
    (repo / "zensical.toml").write_text('[project]\nnav = [{ "Home" = "index.md" }]\n')
    (repo / "tests").mkdir()
    shutil.copyfile(SHARED / "tests/test_docs_nav.py", repo / "tests/test_docs_nav.py")

    def pytest_run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", repo / "tests"],
            capture_output=True,
            text=True,
            check=False,
        )

    failed = pytest_run()
    assert failed.returncode == 1
    assert "does not draw it with docs_hooks.mermaid_svg.fence" in failed.stdout
    nav = '[project]\nnav = [{ "Home" = "index.md" }]\n'
    (repo / "docs_hooks").mkdir()
    (repo / "docs_hooks" / "mermaid_svg.py").write_text("")
    # The fence alone would replace Zensical's whole extension list.
    (repo / "zensical.toml").write_text(nav + FORMAT_LINE)
    dropped = pytest_run()
    assert dropped.returncode == 1
    assert "drops Zensical's default extension" in dropped.stdout
    template = (SKILL / "templates" / "markdown_extensions.toml").read_text()
    (repo / "zensical.toml").write_text(nav + "\n" + template)
    assert pytest_run().returncode == 0, pytest_run().stdout
    # Another formatter on the mermaid fence is a change to Zensical's default.
    div = template.replace("docs_hooks.mermaid_svg.fence", "pymdownx.superfences.fence_div_format")
    (repo / "zensical.toml").write_text(nav + "\n" + div)
    changed = pytest_run()
    assert changed.returncode == 1
    assert "superfences drops Zensical's mermaid fence" in changed.stdout


def test_the_extension_guard_allows_choices_and_catches_losses(tmp_path: Path) -> None:
    import tomllib

    from zensical.config import DEFAULT_MARKDOWN_EXTENSIONS

    repo = tmp_path / "site"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "index.md").write_text("# Home\n")
    (repo / "tests").mkdir()
    shutil.copyfile(SHARED / "tests/test_docs_nav.py", repo / "tests/test_docs_nav.py")
    nav = '[project]\nnav = [{ "Home" = "index.md" }]\n'
    template = (SKILL / "templates" / "markdown_extensions.toml").read_text()
    assert "anchor_linenums = true" in template and "permalink = true" in template

    def verdict(extensions: str) -> subprocess.CompletedProcess[str]:
        (repo / "zensical.toml").write_text(nav + extensions)
        tomllib.loads(nav + extensions)  # the case itself is valid TOML
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", repo / "tests"],
            capture_output=True,
            text=True,
            check=False,
        )

    # A site's own value, its own extension, its own extra fence: all allowed.
    own = template.replace("anchor_linenums = true", "anchor_linenums = false")
    own += "[project.markdown_extensions.pymdownx.snippets]\n"
    own = own.replace(
        'custom_fences = [{ name = "mermaid"',
        'custom_fences = [{ name = "math", class = "arithmatex" }, { name = "mermaid"',
    )
    assert verdict(own).returncode == 0, verdict(own).stdout
    # The list form, with Zensical's defaults and no settings, keeps every extension
    # but leaves out their default settings.
    names = ", ".join(f'"{name}"' for name in DEFAULT_MARKDOWN_EXTENSIONS)
    listed = verdict(f"markdown_extensions = [{names}]\n")
    assert listed.returncode == 1
    assert "leaves out Zensical's default" in listed.stdout
    assert "AttributeError" not in listed.stdout
    # The list form with a mermaid block: the fence is found, not an AttributeError.
    (repo / "docs" / "index.md").write_text("# Home\n\n```mermaid\ngraph LR\n  A --> B\n```\n")
    (repo / "docs_hooks").mkdir()
    (repo / "docs_hooks" / "mermaid_svg.py").write_text("")
    # Zensical calls { object = ... } as a factory for the formatter, so that form is not
    # the renderer: both tests refuse it.
    obj = template.replace(
        'format = "docs_hooks.mermaid_svg.fence"',
        'format = { object = "docs_hooks.mermaid_svg.fence" }',
    )
    assert obj != template
    factory = verdict(obj)
    assert "does not draw it with docs_hooks.mermaid_svg.fence" in factory.stdout
    assert "superfences drops Zensical's mermaid fence" in factory.stdout
    fence = '{ name = "mermaid", class = "mermaid", format = "docs_hooks.mermaid_svg.fence" }'
    superfences = f'{{ "pymdownx.superfences" = {{ custom_fences = [{fence}] }} }}'
    as_list = verdict(f"markdown_extensions = [{names}, {superfences}]\n")
    assert "AttributeError" not in as_list.stdout
    assert "does not draw it with docs_hooks.mermaid_svg.fence" not in as_list.stdout
    # Without the fence, the same list form is caught.
    caught = verdict(f"markdown_extensions = [{names}]\n")
    assert "does not draw it with docs_hooks.mermaid_svg.fence" in caught.stdout
    (repo / "docs" / "index.md").write_text("# Home\n")
    # An empty table loads none of the defaults.
    empty = verdict("markdown_extensions = {}\n")
    assert empty.returncode == 1
    assert "drops Zensical's default extension abbr" in empty.stdout
    # The mermaid fence renamed is Zensical's mermaid fence dropped.
    renamed = verdict(template.replace('name = "mermaid"', 'name = "diagram"'))
    assert renamed.returncode == 1
    assert "drops Zensical's mermaid fence" in renamed.stdout
    # A default setting left out.
    lost = verdict(template.replace("permalink = true\n", ""))
    assert lost.returncode == 1
    assert "toc leaves out Zensical's default ['permalink']" in lost.stdout


def test_check_reports_a_mermaid_site_whose_zensical_toml_does_not_parse(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("```mermaid\ngraph LR\n  A --> B\n```\n")
    run(repo)
    (repo / "zensical.toml").write_text("[project\n" + FORMAT_LINE)
    result = run("--check", repo)
    assert result.returncode == 1
    assert "zensical.toml does not parse" in result.stdout


def test_a_figure_entry_written_as_a_table_counts_as_listed(tmp_path: Path) -> None:
    repo = site(tmp_path)
    (repo / "docs" / "flow.md").write_text("```mermaid\ngraph LR\n  A --> B\n```\n")
    (repo / "zensical.toml").write_text(
        '[project]\nextra_css = ["stylesheets/figures.css"]\n'
        'extra_javascript = ["javascripts/reveal.js", '
        '{ path = "javascripts/figures.js", defer = true }]\n'
        + FORMAT_LINE
        + 'theme.custom_dir = "overrides"\n'
    )
    run(repo)
    assert "does not list" not in run("--check", repo).stdout


def test_check_reports_a_site_whose_fonts_the_fallback_faces_do_not_match(
    tmp_path: Path,
) -> None:
    """shared.css's fallback faces are sized for Inter and JetBrains Mono, so a site whose
    theme sets other fonts, font = false, or the classic variant's Roboto default is
    reported; an unset font on the modern variant (Zensical's default) is Inter already."""
    repo = site(tmp_path)
    run(repo)
    assert run("--check", repo).returncode == 0
    toml = repo / "zensical.toml"
    good = toml.read_text()
    for theme, shown in (
        ('theme.variant = "classic"\n', "font.text = 'Roboto'"),
        ('theme.variant = "classic"\n' + FONT_LINES.split("\n")[0] + "\n", "font.code"),
        ("theme.font = false\n", "font = false"),
        (
            'theme.font.text = "Roboto"\ntheme.font.code = "JetBrains Mono"\n',
            "font.text = 'Roboto'",
        ),
        ('theme.font.text = "Inter"\ntheme.font.code = "Fira Code"\n', "font.code = 'Fira Code'"),
    ):
        toml.write_text(good.replace(FONT_LINES, theme))
        result = run("--check", repo)
        assert result.returncode == 1, (theme, result.stdout)
        assert shown in result.stdout and "fallback faces" in result.stdout
    # Unset keys take the modern variant's defaults, which are the matched fonts.
    for theme in ("", 'theme.variant = "modern"\n', FONT_LINES.split("\n")[0] + "\n"):
        toml.write_text(good.replace(FONT_LINES, theme))
        assert run("--check", repo).returncode == 0, theme
    # The table form techne's own zensical.toml uses passes like the dotted keys.
    toml.write_text(
        good.replace(FONT_LINES, "").replace('theme.custom_dir = "overrides"\n', "")
        + '[project.theme]\ncustom_dir = "overrides"\n'
        'font.text = "Inter"\nfont.code = "JetBrains Mono"\n'
    )
    assert run("--check", repo).returncode == 0
