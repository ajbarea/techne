---
description: "Verify a LaTeX project's bibliography: lint offline, verify against arXiv, Crossref and OpenReview, and check every cited key rendered."
---

# `dokimasia:check`

Verify a LaTeX project's bibliography: lint any `.bib` or hand-written `thebibliography` offline, resolve its identifiers against arXiv, Crossref and OpenReview, and confirm every cited key rendered.

Part of [dokimasia](../plugins/dokimasia.md): `/plugin install dokimasia@techne`.
Named for the Athenian *dokimasia*, the scrutiny of a candidate's credentials before office.

## When to use

- "Check my citations." "Verify `references.bib`."
- Before submitting a paper.
- A reference list may contain fabricated or drifted entries.
- Any point where the alternative is trusting an entry because it looks right.

It checks metadata, not claims. Whether a sentence describes its source correctly is a reading task it cannot do.

## Usage

Invoke by name in Claude Code:

```
/dokimasia:check
```

Or run the script directly from a techne checkout. It uses only the standard library and needs Python 3.11 or later; `verify` also loads `polite_http.py` from the plugin's `_shared/` folder. `--no-project` keeps `uv` from creating a `.venv` in your project; `python3` works too:

```
uv run --no-project --quiet python plugins/dokimasia/skills/check/scripts/dokimasia.py [--root DIR] [--require-built] [--no-cache] [{lint,verify,rendered}] [DOC.tex ...]
```

| Mode | Network | Checks |
|---|---|---|
| `lint` | no | Identifiers present and well formed, no duplicate keys across files, no dangling citation, no orphan entry, no citation of a key the reading log stages as unread. |
| `verify` | yes | Title, first-author surname and year against the arXiv, Crossref or OpenReview record. An entry that lives only on OpenReview is also checked for its venue and decision status. |
| `rendered` | no | Every key a document cites is in its `.bbl`, or has a `\bibitem` in its hand-written list. |

The mode defaults to `lint`. Exit codes: `0` nothing failed, `1` findings, `2` usage or configuration error (an unknown config key is one). For `verify`, only drift exits 1: unresolved, unverifiable and uncompared entries are listed on stdout and the run still exits 0, so read the summary line (`verified N, exempt N, unresolved N, ...`) before calling a bibliography verified.

## Why three passes

They fail differently. `lint` is deterministic and fit for every push. `verify` depends on third-party APIs, so a push gate would fail for reasons that have nothing to do with the bibliography; run it on a schedule, where it reports rather than blocks. `rendered` needs a built document.

## Verify keeps its outcomes apart

Conflating them is how a blind spot goes quiet.

- **Verified**: resolved and matched.
- **Drift**: resolved, and the file differs from the source.
- **Unresolved**: the entry has an identifier and the lookup did not answer. The reason is printed. This says nothing about the entry, and a throttled host is waited out rather than counted. Requests to each host are spaced across processes, and `Retry-After` is honored. A host that answers 403 is not asked again for 24 hours.
- **Unverifiable**: no `eprint`, no `doi` and no OpenReview link or venue (for a hand-written entry, no arXiv id or DOI printed), or an OpenReview entry with no forum id whose title found no record, so nothing can be resolved. Named on every run.
- **Uncompared**: a hand-written entry whose identifier resolved but which does not quote its title, so nothing printed can be matched to the record. Named on every run, and never counted as verified.
- **Exempt**: listed in the config with a reason. The reason is printed.

A failed lookup is never cached. A 200 response that does not parse counts as a failed lookup, and only a valid empty arXiv feed means "no such record".

Year is compared only where it is sound: against the arXiv posting year for an arXiv preprint, and against either the issued or the print year for a DOI entry. A venue-dated entry is never checked against its preprint's arXiv year.

## Hand-written reference lists

A document that writes its list by hand in `thebibliography`, and uses no BibTeX or biblatex, has no `.bib` and no `.bbl`, and its `\bibitem`s are its entries; one that uses `\bibliography`, `\addbibresource` or `\printbibliography` is checked as a BibTeX document and its `thebibliography` is not read. `rendered` checks that every cited key has a `\bibitem`. `lint` catches a duplicate `\bibitem`, a citation without one, and an item nothing cites, but does not require an identifier, since printed styles routinely drop the DOI. Items may sit in an `\input` file inside the block. Conditionals are not evaluated, so a list inside `\iffalse` is read: that can only add entries, while evaluating them deleted live text. A `.bbl` pasted in with `\input` is build output: it counts as rendered, and its entries are checked in the `.bib` it came from. `verify` resolves only an arXiv id or DOI printed in the item, and compares the item with the record only where it quotes its title (IEEE, Chicago, MLA): the quoted title by the `.bib` rule, the first surname before it against the source's family name, and the year. Only the first quoted span counts, and not when `In` appears before it, where it names the containing book. Anywhere else the printed text does not say which part is the title, so the item is reported as **uncompared**: the work exists, and whether the entry describes it is left to a human. Vancouver initials and Spanish double surnames read as first-author drift, never a pass on a given name; author text it cannot split into names, or a title printed before any author, leaves the item uncompared. It never searches by title: a search hit is weaker evidence than a resolved identifier.

## Rendered

Documents are derived: any `.tex` with a `\documentclass` outside a comment. A `subfiles` child is not a document. Citations are read from the document and every file it reaches through `\input`, `\include`, `\subfile` and the `\import` family, for natbib and biblatex commands in any capitalisation. Comments, `\verb`, verbatim text and macro definitions are skipped. A document is checked against the bibliographies it names with `\bibliography` or `\addbibresource`, or all of them when it names none. `\nocite{*}` counts every entry of those bibliographies as cited, and lint names the documents where that happens. Keys are parsed out of the `.bbl` (`\bibitem` for BibTeX, `\entry` for biber), so `li2020` does not pass because `li2020b` rendered.

The `.bbl` is the same stem in `outdir` when set and present there, else beside the `.tex`. An `exclude` entry that matches no directory is named in the output. A document with no `.bbl` is reported as not built, with a count in the summary line. `--require-built` makes that a failure for a document that cites something or names a bibliography. `rendered` also names the `.tex` files under a document's directory that no document reaches, so an include form the tool does not follow is visible.

## Configuration

Optional. Put `dokimasia.toml` at the project root, or a `[tool.dokimasia]` table in `pyproject.toml`; when both exist, `dokimasia.toml` wins. An unknown key is an error. The root is `--root`, else the nearest ancestor holding a config, else the git top-level, else the current directory.

```toml
bib = ["references.bib"]        # default: every *.bib under the root
exclude = ["vendor", "old/drafts"] # a name skips that directory anywhere; a path with / is
                                # a prefix from the root
cache = ".dokimasia-cache.json" # verify cache; must stay inside the root
outdir = "build"                # where builds write the .bbl, relative to each document
orphans = true                  # report entries nothing cites
[intake]                        # optional reading log
file = "related-work/intake.md"
staged_headings = ["not yet positioned", "do not cite"]
[exempt.title]                  # key = reason
smith2024x = "arXiv's own title misspells a word"
[exempt.record]                 # key = reason: skips first author and year
```

The sample shows values, and the defaults are `orphans = true`, `cache = ".dokimasia-cache.json"` and `staged_headings = ["not yet positioned", "do not cite"]`; `bib` defaults to every `*.bib` under the root. A configured intake file that does not exist is an error, as is a cache file that is not a JSON object. Cached records expire after 14 days. `--no-cache` makes `verify` neither read nor write the cache, so a read-only check leaves the project unchanged. Hidden directories, `node_modules` and broken symlinks are always skipped, and an unreadable file is named on stderr as `cannot read`. Every exemption needs a reason, and one naming a key that is not in the bibliography is a lint finding. Set `DOKIMASIA_MAILTO` to use Crossref's polite pool.

## Output

Each finding and each list starts with a `dokimasia:` line; a drift finding adds two indented lines, `file  :` and `source:`, and a list adds one indented line per entry. Drift and lint findings go to stderr; the summary and `verify`'s unresolved, unverifiable and uncompared lists go to stdout. `verify` waits 3 seconds between arXiv or OpenReview lookups. A lookup that answers 429 or 503 (or 406 from arXiv) waits for `Retry-After`, else 5, 20 and 60 seconds, and is retried up to three times; no lookup waits longer than 90 seconds in all.

## Testing it

`make test-unit` covers the parser, the config rules, the citation and `.bbl` readers, the lookup and cache behaviour, and the exit codes against scratch projects. The lookups are faked; no test touches the network.

## See also

- [`graphe:latex`](latex.md): builds the document whose `.bbl` `rendered` reads.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/dokimasia/skills/check/SKILL.md) holds the full instructions Claude follows for this skill.
