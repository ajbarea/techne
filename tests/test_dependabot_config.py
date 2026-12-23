"""The Dependabot config and its template: the pull request titles they produce."""

from __future__ import annotations

import pytest
import yaml
from conftest import ROOT


@pytest.mark.parametrize("name", [".github/dependabot.yml", "templates/dependabot.yml.example"])
def test_the_scope_is_named_once(name: str) -> None:
    """`include: scope` puts (deps) or (deps-dev) after the prefix, so a prefix with its own
    scope gives `ci(deps)(deps): bump ...`."""
    updates = yaml.safe_load((ROOT / name).read_text())["updates"]
    assert updates
    for update in updates:
        message = update["commit-message"]
        assert message["include"] == "scope", update["package-ecosystem"]
        assert message["prefix"] in ("chore", "ci"), update["package-ecosystem"]
