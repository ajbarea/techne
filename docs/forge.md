---
description: "How techne, klepsydra and a private settings repo work together as one agent workflow, from an idea to a merged change, and which tool acts at each step."
---

# The Forge

techne is one of three repos that work together as one agent workflow, called the Forge. This page shows which tool acts at each step of that workflow and links the page that explains it. techne does not need the other two: every plugin here also works alone.

| Repo | Its job |
| --- | --- |
| techne | The craft: the skills, guards and checks an agent uses inside a session |
| [klepsydra](https://github.com/ajbarea/klepsydra) | The clock: a live wall of every session, the usage limits, and the `fleet` command that starts, resumes and closes agents |
| A private settings repo | The hearth: the instructions, memory and personal skills that follow one person to each machine |

## From an idea to a merged change

A change passes through these steps in order. Small ones skip some: a typo needs no idea triage and no fleet.

| Step | What acts |
| --- | --- |
| 1. Check whether an idea is new | [`heuresis:idea`](skills/idea.md) searches papers, patents, products and your own work |
| 2. Track it | [`techne:board`](skills/board.md) keeps every repo's work on one board, by stage |
| 3. Start an agent on it | `fleet brief` writes its task and [`fleet/launch.sh`](https://github.com/ajbarea/klepsydra/blob/main/docs/fleet.md) starts it, on a Claude account with allowance left |
| 4. Keep it from doing harm | [phylax](plugins/phylax.md), once you switch its guards on, checks commits, pushes and pull requests; the [fleet guard](https://github.com/ajbarea/klepsydra/blob/main/docs/fleet-guard.md) refuses ways around the fleet's own rules |
| 5. Run its tests | [`techne:audit`](skills/audit.md) runs the repo's lint and tests; [`fleet heavy`](https://github.com/ajbarea/klepsydra/blob/main/docs/heavy.md) makes heavy runs wait until there is room |
| 6. Push it | In klepsydra, the [push gate](https://github.com/ajbarea/klepsydra/blob/main/docs/ci-gate.md) refuses a branch whose fast checks have not passed |
| 7. Review it | [`techne:elenchus`](skills/elenchus.md) sends in a reviewer who did not write the change |
| 8. Merge it on green | You merge. The [CI watch](https://github.com/ajbarea/klepsydra/blob/main/docs/ci-watch.md) reports red runs; [`techne:ci-audit`](skills/ci-audit.md) explains and fixes them |
| 9. See what changed | klepsydra's [What's new](https://github.com/ajbarea/klepsydra/blob/main/docs/whats-new.md) lists each change in one plain line |

## Between changes

Work also has to stay tidy and remembered, or the next change starts from a worse place.

| To | Use |
| --- | --- |
| Keep the repos in step | [`techne:sisters`](skills/sisters.md) |
| Keep the docs true | [`techne:docsync`](skills/docsync.md) |
| Carry a correction into the next piece of work | [`techne:lessons`](skills/lessons.md) |
| See which worktrees and branches are finished | `fleet tidy report` |

## When something needs you

| You want to know | Look at |
| --- | --- |
| Who is waiting for an answer | **Needs you** on the wall |
| Whether the fleet is healthy | `fleet doctor` |
| What happened, and when | `fleet trace`, one timeline from every log |

The [fleet reference](https://github.com/ajbarea/klepsydra/blob/main/docs/fleet.md) covers every `fleet` command.

## The other plugins

The rest of techne works beside this path. [graphe](plugins/graphe.md) makes papers, decks and videos, and [dokimasia](plugins/dokimasia.md) checks their references. [epistole](plugins/epistole.md) reads Gmail, and [schole](plugins/schole.md) reads a course site. [keryx](plugins/keryx.md) speaks each reply, and the wall lights up the portrait of the session that is talking.
