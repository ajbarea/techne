<!-- budget: 680 words -->
# Lessons for projects and app UI

Read with `common.md` before building or restyling a project's user-facing surface.

## Reference to beat

- [klepsydra](https://github.com/ajbarea/klepsydra), for a live wall that reads at a glance.
- Before calling the work done, open the reference and the new work side by side and name one way the new one is better and one way it is worse.

### segmented-view-switch: Switch two views of the same data with one segmented control

- **Rule:** Switch between two views of the same data with one segmented icon control: the shown view filled, each segment named on hover and focus, no counts in it.
- **Why:** The owner loved one segmented switch that replaced two buttons and a count.
- **Since:** 2026-12-20
- **Check:** guidance: whether two panels are views of the same data is a judgment.

### question-the-form: Mock a different form before polishing the current one

- **Rule:** Before refining a layout, mock two or three different forms on real data (a timeline, a dial) and let `/techne:seele` or the owner pick.
- **Why:** A card wall polished for weeks hid lock waits and stale agents that one round of real-data mockups showed.
- **Since:** 2026-12-01
- **Check:** guidance: whether a form fits a question is a judgment.

### measure-before-cutting-motion: Profile motion on the real target before removing it

- **Rule:** When motion carries meaning, measure frame times in the shipping runtime on the real GPU before cutting it.
- **Why:** A panel's winning design cut animated flow as a hedge against a cost nobody had measured.
- **Since:** 2026-12-01
- **Check:** guidance: frame budgets depend on the device.

### one-purpose-per-surface: Give each purpose its own surface

- **Rule:** When two lists serve different people or purposes (what waits on the owner, what the agents are doing), give each its own entry point, title and layout; never stack them in one panel.
- **Why:** A drawer that stacked the owner's to-dos over the agents' work log, under one button and one count, was rejected outright.
- **Since:** 2026-11-25
- **Check:** guidance: whether two lists share a purpose is a judgment.

### cutting-edge-ux: Build motion and character at the level the owner describes

- **Rule:** Aim for the highest-quality UI and current state-of-the-art UX; when the owner names a bar ("like a video game idle", "like a visual novel"), research how that is done today and build it with purpose-made assets, never a CSS stand-in.
- **Why:** A plan to make the wall's cast "breathe" with a scale wobble was rejected; the owner wanted realistic idle loops, which generated start-equals-end-frame video delivers.
- **Since:** 2026-11-14
- **Check:** guidance: the owner judges the feel; a gate cannot.

### look-at-the-gui: A dashboard shows what files hide

- **Rule:** When a tool has a web UI, open it at 1920 wide alongside reading its config.
- **Why:** A dashboard flagged benchmarks as dominated by system calls, which the config and code never said.
- **Since:** 2026-11-04
- **Check:** guidance: a person reads the page.

### performance-first: Performance before security when they trade off, above a security floor

- **Rule:** Check data structures and repeated work in any code you touch, and fix what you find; security stays a floor.
- **Why:** Tools that run on every call make every slowdown felt everywhere.
- **Since:** 2026-11-03
- **Check:** guidance: `tests/test_hook_latency.py` covers the hooks; a general rule cannot be gated.

### yagni: Flag speculative work

- **Rule:** Before building, name the current caller; with none, flag it as speculative and defer it.
- **Why:** Presumptive infrastructure took over a release cycle and had no user.
- **Since:** 2026-05-16
- **Check:** guidance: whether a caller will exist cannot be computed.
- **Reviewed:** 2026-11-20

### harness-first: Built-ins before scripts

- **Rule:** Check the harness's built-ins and changelog before building a mechanism, and say what gap the new one fills.
- **Why:** A home-grown copy goes stale and misses improvements.
- **Since:** 2026-10-25
- **Check:** guidance: whether a built-in covers a need is a judgment.

## Retired
