"""Differential test: cleanup.py's `## cleanup` reader against a real CommonMark parser.

The property: whenever CommonMark (markdown-it-py) renders a `## cleanup` heading followed, before
the next heading of level 1 or 2, by a list item whose text reads `prune: off`, cleanup.py's
load_config either reads prune off or reports a config error, so prune refuses. It must never drop
a setting a reader can see. The reverse holds too: where CommonMark shows no `prune: off` text
under `## cleanup`, load_config never reads prune off (it may refuse). Generated documents combine
fences (backtick and tilde, with and without an info string, nested, unclosed, indented, in a list
item), HTML comments (whole, split, mid-line, unclosed, an opener or closer inside a fence), block
quotes, HTML blocks, lists, a byte-order mark, CRLF, invisible and look-alike characters, character
references and inline HTML tags inside a word, near-miss keys, and indented code at the top level,
by a tab and in a list item, seeded with every repro from the review rounds of techne#394.
"""

from __future__ import annotations

import importlib.util
import itertools
import random
import re
import unicodedata
from pathlib import Path

import pytest
from conftest import CLEANUP_SCRIPT
from markdown_it import MarkdownIt

spec = importlib.util.spec_from_file_location("cleanup_section_diff", CLEANUP_SCRIPT)
assert spec and spec.loader
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)

MD = MarkdownIt("commonmark")

# What a reader sees: invisible characters show as nothing, and these Cyrillic and Greek letters
# as the Latin ones. Written here on its own, not taken from cleanup.py.
SEEN = str.maketrans(
    {
        **dict.fromkeys(map(chr, (0xAD, 0x180E, 0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF)), ""),
        "\u0430": "a",
        "\u0435": "e",
        "\u043e": "o",
        "\u0440": "p",
        "\u0441": "c",
        "\u0443": "y",
    }
)
PRUNE_OFF = re.compile(r"^prune\s*:\s*off\b")


def seen(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(SEEN).strip().lower()


def inline_text(token) -> str:
    out = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            out.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            out.append(" ")
    return "".join(out)


def shows_prune_off(text: str) -> bool:
    """Whether CommonMark renders a `## cleanup` heading and, under it, a `prune: off` item.
    A leading byte-order mark is dropped first, as cmark, the reference parser, drops it
    (markdown-it-py keeps it as text)."""
    tokens = MD.parse(text.removeprefix("\ufeff"))
    in_section, items = False, 0
    for n, tok in enumerate(tokens):
        if tok.type == "heading_open" and tok.tag in ("h1", "h2"):
            in_section = tok.tag == "h2" and seen(inline_text(tokens[n + 1])) == "cleanup"
        elif tok.type == "list_item_open":
            items += 1
        elif tok.type == "list_item_close":
            items -= 1
        elif (
            tok.type == "inline"
            and in_section
            and items
            and PRUNE_OFF.match(seen(inline_text(tok)))
        ):
            return True
    return False


def shows_prune_off_text(text: str) -> bool:
    """Whether CommonMark shows, under a `## cleanup` heading, a line of text that reads
    `prune: off`: a list item, a paragraph line (the documented no-bullet form) or a lazily
    continued `- prune: off`. Code blocks and HTML blocks hold no inline text, so they never
    count."""
    tokens = MD.parse(text.removeprefix("\ufeff"))
    in_section = False
    for n, tok in enumerate(tokens):
        if tok.type == "heading_open" and tok.tag in ("h1", "h2"):
            in_section = tok.tag == "h2" and seen(inline_text(tokens[n + 1])) == "cleanup"
        elif tok.type == "inline" and in_section and tokens[n - 1].type != "heading_open":
            lines, line = [], []
            for child in tok.children or []:
                if child.type in ("softbreak", "hardbreak"):
                    lines.append("".join(line))
                    line = []
                elif child.type in ("text", "code_inline"):
                    line.append(child.content)
            lines.append("".join(line))
            if any(PRUNE_OFF.match(re.sub(r"^[-*+]\s+", "", seen(x))) for x in lines):
                return True
    return False


def reads_prune_off(root: Path, text: str) -> bool:
    (root / ".claude" / "skill-context.md").write_bytes(text.encode("utf-8"))
    cfg = cleanup.load_config(root)
    return not cfg.errors and cfg.prune_off is not None


def reads_or_refuses(root: Path, text: str) -> bool:
    (root / ".claude" / "skill-context.md").write_bytes(text.encode("utf-8"))
    cfg = cleanup.load_config(root)
    return bool(cfg.errors) or cfg.prune_off is not None


# Every repro the review rounds found, each a document CommonMark shows prune off in.
SEEDS = [
    "## Cleanup\n- prune: off (registered report)\n",
    "\ufeff## cleanup\n- prune: off\n",
    "```\n## cleanup\n- prune: on\n```\n\n## cleanup\n- prune: off\n",
    "## cleanup\n```\n## x\n```\n- prune: off\n",
    "## cleanup <!-- techne -->\n- prune: off (registered report)\n",
    "## notes\n- step:\n  ```sh\n  make x\n- next\n\n"
    "## cleanup\n- prune: off (registered report)\n",
    "## notes\n- step:\n  ```sh\n- next\n## cleanup\n- prune: off (registered report)\n",
    "## cleanup\n- **prune**: off (registered report)\n",
    "## cleanup\n- `prune`: off\n",
    "## cleanup\n- `prune: off`\n",
    "## cleanup\n1. prune: off\n",
    "## cleanup\n- prune\uff1a off\n",
    "## cleanup\n- pr\u200bune: off\n",
    "## cleanup\n- pru\u00adne: off\n",
    "> note\n## cleanup\n- prune: off (registered report)\n",
    "## cleanup\n\n> registered report\n- prune: off\n",
    "<div>\n\n## cleanup\n- prune: off\n",
    "> ## cleanup\n> - prune: off\n",
    "```\n<!--\n```\n## cleanup\n- prune: off\n\n## x\n<!-- reviewed: 2026-11-01 -->\n",
    "## cleanup\n```yaml\nprune: off\n```\n- prune: off\n",
    "## cleanup\n- \u0440rune: off\n",
    "## cleanup\n- prun\u0435: off\n",
    "## clean&#117;p\n- pr&#117;ne: off\n",
    "## clean&#x75;p\n- pr&#x75;ne: off\n",
    "## clean<b></b>up\n- pr<b></b>une: off\n",
    "## clean&#x200b;up\n- pr&#x200b;une: off\n",
]

# Near misses CommonMark shows as another heading; cleanup.py refuses them, checked elsewhere.
NEAR_MISSES = [
    "## cleanup:\n- prune: off\n",
    "## Cleanup settings\n- prune: off (registered report)\n",
]

PREFIXES = [
    "",
    "# Notes\n\n",
    "```\ncode\n```\n\n",
    "~~~md\n## cleanup\n- prune: on\n~~~\n\n",
    "````\n```\n## cleanup\n```\n````\n\n",
    "```\n<!--\n```\n\n",
    "    indented code\n\n",
    "- step:\n  ```sh\n  make x\n- next\n\n",
    "<!-- a whole comment -->\n\n",
    "<!--\nsplit\ncomment\n-->\n\n",
    "text <!-- mid-line\n\n",
    "<!-- unclosed\n\n",
    "> a quote\n",
    "> a quote\n\n",
    "<details>\n\n",
    "<div>\n",
    "- a\n- b\n\n",
    "| k | v |\n|---|---|\n| a | b |\n\n",
]
HEADINGS = [
    "## cleanup\n",
    "## Cleanup\n",
    "## cleanup ##\n",
    "Cleanup\n-------\n",
    "## cleanup <!-- x -->\n",
    "## clean<!-- -->up\n",
    "## Cleanup settings\n",
    "> ## cleanup\n",
    "## clean&#117;p\n",
    "## Clean&#X55;p\n",
    "## clean&#x200b;up\n",
    "## clean&shy;up\n",
    "## clean<b></b>up\n",
    "## <em>clean</em>up\n",
]
GAPS = ["", "\n", "<!-- note -->\n", "Some prose.\n", "```\nexample\n```\n", "> quoted\n"]
BODIES = [
    "- prune: off\n",
    "- prune: off (registered report)\n",
    "* prune: off\n",
    "1. prune: off\n",
    "- **prune**: off\n",
    "- **prune:** off\n",
    "- `prune`: off\n",
    "- PRUNE: OFF\n",
    "- prune\uff1a off\n",
    "- pr\u200bune: off\n",
    "- \u0440rune: off\n",
    "> - prune: off\n",
    "<details>\n\n- prune: off\n\n</details>\n",
    "- review_days: 90\n- prune: off\n",
    "```yaml\nprune: off\n```\n- prune: off\n",
    "- prune: off <!-- why -->\n",
    "- pr&#117;ne: off\n",
    "- pr&#x75;ne: off\n",
    "- pr&shy;une: off\n",
    "- pr&#x200b;une: off\n",
    "- prune&colon; off\n",
    "- prune: &#111;ff &amp; kept\n",
    "- pr<b></b>une: off\n",
    '- <span class="k">pr</span>une: off\n',
    "- `pr&#117;ne`: off\n",  # a code span keeps the reference literal
    "- pr\\&#117;ne: off\n",  # an escape keeps it literal too
    "- prune&bogus;: off\n",  # an unknown entity shows as typed
    "- <prune:off>\n",  # an autolink whose text reads prune:off
    "- prune: <http://x.org/off>\n",
    # Indented code (CommonMark 4.4), at the top level, by a tab, and inside a list item: no
    # list item shows, so prune off must not be read.
    "    - prune: off (registered report)\n",
    "\n    - prune: off\n",
    "\t- prune: off\n",
    "  \t- prune: off\n",
    "- keep: x\n\n      - prune: off\n",
    "- keep: x\n\n\t  - prune: off\n",
    "- keep: x\n      - prune: off\n",  # a paragraph continuation, shown as text
    "- keep: x\n    - prune: off\n",  # a nested item
    "- keep: x\n\n    - prune: off\n",  # a nested item after a blank line
    "<!-- c -->    - prune: off\n",  # an HTML block's raw text
    "<!-- c -->\n    - prune: off\n",
]
SUFFIXES = ["", "\n## next\n- x\n", "\n<!-- reviewed: 2026-11-01 -->\n", "\n```\n", "\n-->\n"]


def documents():
    yield from SEEDS + NEAR_MISSES
    for n, (pre, head, body) in enumerate(itertools.product(PREFIXES, HEADINGS, BODIES)):
        gap, suf = GAPS[n % len(GAPS)], SUFFIXES[n % len(SUFFIXES)]
        yield pre + head + gap + body + suf
    rng = random.Random(394)
    for _ in range(1500):
        doc = "".join(rng.choice(p) for p in (PREFIXES, HEADINGS, GAPS, BODIES, SUFFIXES))
        if rng.random() < 0.3:
            doc = doc.replace("\n", "\r\n")
        if rng.random() < 0.1:
            doc = "\ufeff" + doc
        yield doc


def test_every_seed_shows_prune_off_to_commonmark():
    hidden = [s for s in SEEDS if not shows_prune_off(s)]
    assert hidden == [], hidden


def test_a_shown_prune_off_is_read_or_refused(tmp_path):
    (tmp_path / ".claude").mkdir()
    shown = dropped = 0
    failures = []
    for doc in documents():
        if not shows_prune_off(doc):
            continue
        shown += 1
        if not reads_or_refuses(tmp_path, doc):
            dropped += 1
            failures.append(doc)
    assert shown > 1000, shown  # the generator reaches the property, not only its edges
    assert failures == [], f"{dropped} of {shown} dropped, first: {failures[:5]!r}"


def test_prune_off_is_read_only_where_commonmark_shows_it(tmp_path):
    # The reverse property: a document CommonMark shows no `prune: off` text under `## cleanup`
    # in may be refused, but never read as prune off (code, raw HTML, another section).
    (tmp_path / ".claude").mkdir()
    hidden = 0
    failures = []
    for doc in documents():
        if shows_prune_off_text(doc):
            continue
        hidden += 1
        if reads_prune_off(tmp_path, doc):
            failures.append(doc)
    assert hidden > 1000, hidden
    assert failures == [], f"{len(failures)} of {hidden} read, first: {failures[:5]!r}"


def test_the_text_oracle_sees_what_the_item_oracle_sees():
    shown = [d for d in documents() if shows_prune_off(d)]
    assert all(shows_prune_off_text(d) for d in shown)
    assert shows_prune_off_text("## cleanup\nprune: off\n")
    assert not shows_prune_off_text("## cleanup\n\n    - prune: off\n")
    assert not shows_prune_off_text("## cleanup\n<!-- c -->    - prune: off\n")


# Plain sections a reader must read as prune off with no error, so a reader that refuses
# everything fails here (the differential above would pass it).
CANONICAL = [
    head + gap + body
    for head in ("## cleanup\n", "## Cleanup\n", "## cleanup ##\n", "Cleanup\n-------\n")
    for gap in ("", "\n", "<!-- note -->\n")
    for body in (
        "- prune: off\n",
        "- prune: off (registered report)\n",
        "* prune: off\n",
        "- **prune:** off\n",
        "- review_days: 90\n- prune: off\n",
    )
]


def test_a_canonical_section_is_read_as_prune_off_with_no_error(tmp_path):
    (tmp_path / ".claude").mkdir()
    wrong = []
    for doc in CANONICAL:
        assert shows_prune_off(doc), doc
        (tmp_path / ".claude" / "skill-context.md").write_text(doc)
        cfg = cleanup.load_config(tmp_path)
        if cfg.errors or cfg.prune_off is None:
            wrong.append((doc, cfg.errors))
    assert wrong == []


def test_the_oracle_and_the_reader_agree_on_the_plain_section(tmp_path):
    (tmp_path / ".claude").mkdir()
    doc = "## cleanup\n- prune: off\n"
    assert shows_prune_off(doc)
    (tmp_path / ".claude" / "skill-context.md").write_text(doc)
    assert cleanup.load_config(tmp_path).prune_off == "off"
    assert not shows_prune_off("## repo\n- prune: off\n")
    assert not shows_prune_off("```\n## cleanup\n- prune: off\n```\n")


# Inline text whose letters CommonMark shows differently from how they are typed: escapes,
# references, tags and code spans in each order.
INLINE_CASES = [
    "pr\\&#117;ne: off",
    "\\*\\*prune\\*\\*: off",
    "\\`pr&#117;ne\\`: off",
    "\\\\&#117;",
    "\\<b>x\\</b>",
    "`pr&#117;ne`: off",
    "``pr&#117;ne`",
    "`` `pr&#117;ne` ``",
    "clean&#117;p &#X55; &#x200b; &shy; &amp; &notanentity; &copy",
    "pr<b></b>une <span class=\"a\" data-x='y'>off</span> <http://x.org/u> a<b",
    "<em>clean</em>up` <b>` &#117;",
]


def test_the_letters_a_line_shows_match_commonmark():
    for case in INLINE_CASES:
        expected = re.sub(r"[^a-z]", "", seen(inline_text(MD.parseInline(case)[0])))
        assert cleanup.letters(case) == expected, case


ROOT = Path(__file__).resolve().parents[1]


def test_the_setup_template_still_passes_the_cleanup_check():
    # The template's other sections (`## sisters` among them) must not read as cleanup settings.
    text = (ROOT / "plugins/techne/skills/setup/skill-context.template.md").read_text()
    assert cleanup.cleanup_section(cleanup.context_text(text.encode()))[1] is None


def keys(text: str, name: str = "sisters") -> tuple[list[tuple[int, str, str]], list[str]]:
    return cleanup.section_keys(cleanup.context_text(text.encode()), name)


def test_section_keys_reads_key_lines_with_their_line_numbers():
    text = "# ctx\n\n## sisters\n\n- regenerable: a/b\n* Regenerable : c\n\nkeep: d\n"
    assert keys(text) == (
        [(5, "regenerable", "a/b"), (6, "regenerable", "c"), (8, "keep", "d")],
        [],
    )


def test_section_keys_reads_only_its_own_section():
    text = (
        "## repo\n- regenerable: no\n## sisters\n- regenerable: yes\n"
        "### deeper\n- k: in\n# top\n- k: out\n"
    )
    pairs, problems = keys(text)
    assert [(k, v) for _, k, v in pairs] == [("regenerable", "yes"), ("k", "in")]
    assert problems == []
    assert keys("## repo\n- regenerable: x\n") == ([], [])


def test_section_keys_reads_nothing_when_the_heading_appears_twice():
    pairs, problems = keys("## sisters\n- a: 1\n## other\n## sisters\n- b: 2\n")
    assert pairs == []
    assert problems == [
        ".claude/skill-context.md has a `## sisters` section at lines 1, 4 → keep one"
    ]


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("```\n- a: 1\n```\n", "is in a block that is not read"),
        ("<div>\n- a: 1\n</div>\n", "is in a block that is not read"),
        ("> - a: 1\n", "is in a block that is not read"),
        ("\n    - a: 1\n", "is indented 4 or more columns"),
        ("just prose\n", "is not a `- key: value` line"),
        ("<b>- a: 1</b>\n", "is in a block that is not read"),
        ("- 9: no key\n", "is not a `- key: value` line"),
    ],
)
def test_section_keys_names_a_line_it_will_not_read(body, why):
    pairs, problems = keys("## sisters\n" + body)
    assert pairs == []
    assert problems and all(why in p or "not read" in p for p in problems)
    assert any(why in p for p in problems)
    assert problems[0].startswith(".claude/skill-context.md:")


def test_section_keys_skips_notes_blank_lines_and_underlines_without_a_word():
    text = "## sisters\n\n<!-- a note -->\n<!--\n- a: commented out\n-->\n- b: 2\n"
    assert keys(text) == ([(7, "b", "2")], [])
    setext = "sisters\n-------\n- a: 1\n"
    assert keys(setext) == ([(3, "a", "1")], [])


def test_section_keys_stops_reading_at_an_unsure_fence():
    text = "## sisters\n- a: 1\n- item\n  ```\n- b: 2\n"
    pairs, problems = keys(text)
    assert (2, "a", "1") in pairs
    assert all(k != "b" for _, k, _ in pairs)
    assert any(":5 " in p for p in problems)


def test_section_keys_ends_at_the_next_level_two_heading():
    pairs, _ = keys("## sisters\n- a: 1\n## other\n- b: 2\n")
    assert pairs == [(2, "a", "1")]


def test_section_keys_reads_nothing_past_a_fence_commonmark_may_close_elsewhere():
    pairs, problems = keys("## sisters\n- item\n  ```\n  x\n  ```\n- b: 2\n")
    assert pairs == []
    assert problems[-1].startswith(".claude/skill-context.md:6 '- b: 2' is in a block")


def test_section_keys_says_exactly_which_line_and_cuts_it_at_forty_characters():
    long = "prose that runs well past the forty characters a message shows"
    assert keys(f"## sisters\n{long}\n") == (
        [],
        [f".claude/skill-context.md:2 {long[:40]!r} in `## sisters` is not a `- key: value` line"],
    )


@pytest.mark.parametrize(
    "unread", ["```\nx\n```", "<div>\nx\n</div>\n", "    indented", "prose", "> quote\n"]
)
def test_section_keys_keeps_reading_after_a_line_it_will_not_read(unread):
    pairs, problems = keys(f"## sisters\n{unread}\n\n- a: 1\n")
    assert [(k, v) for _, k, v in pairs] == [("a", "1")]
    assert problems


def test_section_keys_drops_an_inline_note_from_a_value():
    assert keys("## sisters\n- a: 1 <!-- why -->\n") == ([(2, "a", "1")], [])


def test_section_keys_leaves_a_line_that_continues_the_item_above():
    # CommonMark renders these two lines as one item: "fleet regenerable: build".
    pairs, problems = keys("## sisters\n- regenerable: fleet\nregenerable: build\n")
    assert pairs == [(2, "regenerable", "fleet")]
    assert problems == [
        ".claude/skill-context.md:3 'regenerable: build' continues the line above, so it is "
        "not a key of its own"
    ]
    assert keys("## sisters\nregenerable: first\n") == ([(2, "regenerable", "first")], [])


@pytest.mark.parametrize(
    "text",
    [
        "## sisters\nk: v\n",
        "sisters\n-------\nk: v\n",
        "## sisters\n### sub\nk: v\n",
        "## sisters\n\nk: v\n",
    ],
)
def test_section_keys_reads_a_bare_key_that_starts_its_own_line(text):
    pairs, problems = keys(text)
    assert [(k, v) for _, k, v in pairs] == [("k", "v")]
    assert problems == []


def test_section_keys_keeps_reading_after_a_continued_line():
    pairs, _ = keys("## sisters\n- a: 1\nb: 2\n\n- c: 3\n")
    assert [(k, v) for _, k, v in pairs] == [("a", "1"), ("c", "3")]
