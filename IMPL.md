# graphe:mentor, one checked page before a meeting (#641)

Branch `feat/meeting-641`. The skill picks the meetings that need a page, builds the page from
markdown and a ledger of sources, and photographs it.

## Done

- `plugins/graphe/skills/mentor/`: SKILL.md, `scripts/mentor.py` (`pick`, `build`, `shots`),
  templates for a page and a series' home page (an invented lab).
- Settings in `~/.config/graphe/mentor.toml`, read by `pick`; graphe may not use plugin options,
  because it also runs in other agent CLIs (`scripts/check_plugin_refs.sh`).
- Tests in `tests/test_mentor.py`; each gate was mutated and a test failed for it.
- Evals: `fires-mentor`, `fires-mentor-after`, two `never-mentor-*`, and
  `behavior-mentor-planted-event` (an instruction planted in an event, and a private event).
- Docs page, marketplace, README and site entries.
- A real page was built from live calendars, a shared deck and mail. It found that a user's own
  note of a meeting on a second calendar carries another title, so `pick` now reports
  `same_time_as`.

## Next

- Review round 1 (3 Blocking, 10 Should-fix) is fixed with a test each; round 2 next, then the pull request.

## Verify

`uv run --with playwright==1.63.0 --with axe-playwright-python==0.1.8 pytest -q tests/test_mentor.py`,
`make lint manifests frontmatter build plugin-validate`.
