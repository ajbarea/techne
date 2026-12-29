"""graphe:slides on a reveal.js web deck, checked and rendered in a real Chromium.

Each case copies the starter deck and breaks one thing. Chromium comes from Playwright
(`playwright install chromium`); a machine without it declares so with
TECHNE_NO_BROWSER=1, or the suite fails rather than skipping every web case unseen. The PDF
export cases read text back with poppler, declared absent the same way by TECHNE_NO_POPPLER=1.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import re
import shutil
import subprocess

import pytest
from conftest import HAVE_POPPLER, NO_POPPLER, needs_poppler

ROOT = pathlib.Path(__file__).resolve().parent.parent
STARTER = ROOT / "plugins" / "graphe" / "skills" / "slides" / "templates" / "web"
OPTED_OUT = os.environ.get("TECHNE_NO_BROWSER") == "1"
HAVE_LIBS = all(
    importlib.util.find_spec(m) is not None for m in ("playwright", "axe_playwright_python")
)


def _chromium_runs() -> bool:
    if not HAVE_LIBS:
        return False
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    try:
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception:
        return False
    return True


HAVE_BROWSER = not OPTED_OUT and _chromium_runs()
# A web case skips only on a declared absence or missing libraries, never on the probe: under
# xdist each worker probes for itself, and the one whose launch failed would skip its share of
# the cases unseen while the presence check passed on another worker. Run, they fail instead.
if OPTED_OUT:
    _NO_BROWSER = "no Chromium (declared by TECHNE_NO_BROWSER)"
else:
    _NO_BROWSER = "playwright or axe-playwright-python is not importable (run through make test)"
needs_browser = pytest.mark.skipif(OPTED_OUT or not HAVE_LIBS, reason=_NO_BROWSER)


def test_the_browser_is_present_or_its_absence_is_declared():
    """Green by absence is the failure this guards."""
    assert HAVE_BROWSER or OPTED_OUT, (
        "Playwright's Chromium is not available and TECHNE_NO_BROWSER is unset: every web "
        "deck case would have skipped or failed. Run `make test-unit` after `uv run --with "
        "playwright==1.63.0 playwright install chromium`, or set TECHNE_NO_BROWSER=1."
    )


def test_poppler_is_present_or_its_absence_is_declared():
    """Green by absence is the failure this guards: the PDF read-back cases need poppler."""
    assert HAVE_POPPLER or NO_POPPLER, (
        "pdftotext or pdfinfo is not on PATH and TECHNE_NO_POPPLER is unset: every PDF "
        "read-back case would have skipped. Install poppler (`sudo apt-get install poppler-utils`, "
        "`brew install poppler`), or set TECHNE_NO_POPPLER=1."
    )


def test_the_pins_agree_everywhere_they_are_written(sl):
    """Every file writing a Playwright, axe or python-pptx version writes the one slides.py uses."""
    files = (
        "Makefile",
        ".github/workflows/validate.yml",
        "plugins/graphe/skills/slides/SKILL.md",
        "docs/skills/slides.md",
        ".claude/skill-context.md",
    )
    for path in files:
        text = (ROOT / path).read_text()
        for pin in re.findall(r"(?:playwright|axe-playwright-python|python-pptx)==[\w.]+", text):
            assert pin in (sl.PLAYWRIGHT, sl.AXE, sl.PPTX), f"{path} pins {pin}"
    for path in files[:4]:
        assert sl.PLAYWRIGHT in (ROOT / path).read_text(), f"{path} does not pin {sl.PLAYWRIGHT}"


def test_the_vendored_reveal_is_the_version_the_skill_names():
    head = (STARTER / "vendor" / "reveal" / "reveal.js").read_text()[:400]
    skill = (STARTER.parent.parent / "SKILL.md").read_text()
    assert "reveal.js" in head
    version = re.search(r"reveal\.js (\d+\.\d+\.\d+)", skill)
    assert version, "SKILL.md names no reveal.js version"
    package = STARTER / "vendor" / "reveal" / "VERSION"
    assert package.read_text().strip() == version.group(1)
    assert f"`{version.group(1)}`" in (STARTER / "vendor" / "reveal" / "reveal.js").read_text()


@pytest.fixture
def web(tmp_path):
    """A copy of the starter deck, with a helper that edits one of its files."""
    deck = tmp_path / "deck"
    shutil.copytree(STARTER, deck)

    def edit(old: str, new: str, name: str = "index.html") -> pathlib.Path:
        path = deck / name
        text = path.read_text()
        assert old in text, f"{old!r} not in {name}"
        path.write_text(text.replace(old, new, 1))
        return deck / "index.html"

    edit.index = deck / "index.html"  # ty: ignore[missing-attribute]
    return edit


CLAIM = "<h2>[Claim headline: one full sentence the figure proves]</h2>"


@pytest.fixture
def never_starts(sl, monkeypatch):
    """The deck of this test never starts, so the check waits its whole limit: 5 s here."""
    assert sl.READY_WAIT_MS == 15000
    monkeypatch.setattr(sl, "READY_WAIT_MS", 5000)


def _check(sl, path, **kw):
    return sl.check(path, **kw)


@needs_browser
def test_the_starter_passes_with_only_its_own_look_to_review(sl, web):
    # Its placeholder text is short, so the centred bodies are reviewed as sparse until real
    # content replaces them; none sits high under its title.
    found = _check(sl, web.index)
    reviewed = [f.gate for f in found if f.severity != "INFO"]
    assert reviewed[:2] == ["own-look", "own-look"]
    assert set(reviewed[2:]) == {"sparse"}
    assert sl.verdict(found)[0] == 0


@needs_browser
def test_a_slide_without_a_heading_blocks(sl, web, gates):
    found = _check(sl, web(CLAIM, "<p>[No heading]</p>"))
    assert ("BLOCK", "no-title") in gates(found)


@needs_browser
def test_low_contrast_text_blocks(sl, web, gates):
    found = _check(sl, web(CLAIM, CLAIM + '<p style="color:#9ca3af">faint</p>'))
    assert ("BLOCK", "contrast") in gates(found)


@needs_browser
def test_an_image_without_alt_text_blocks(sl, web, gates):
    pixel = "data:image/gif;base64,R0lGODlhAQABAAAAACw="
    found = _check(sl, web(CLAIM, CLAIM + f'<img src="{pixel}" width="40" height="40">'))
    assert ("BLOCK", "alt-text") in gates(found)


@needs_browser
def test_a_missing_file_blocks(sl, web, gates):
    found = _check(sl, web(CLAIM, CLAIM + '<img src="figs/gone.png" alt="gone">'))
    assert ("BLOCK", "asset") in gates(found)


def _git(deck: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(deck), *args], check=True, capture_output=True)


@needs_browser
def test_a_file_git_does_not_track_warns_with_its_path(sl, web, gates):
    deck = web.index.parent
    _git(deck, "init", "-q")
    (deck / ".gitignore").write_text("data/\n")
    _git(deck, "add", "-A")
    _git(deck, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "deck")
    found = _check(sl, web.index)
    untracked = [f for f in found if f.gate == "untracked"]
    assert [(f.severity, f.gate) for f in untracked] == [("WARN", "untracked")]
    assert "data/deck-data.js" in untracked[0].message


@needs_browser
def test_a_deck_outside_git_or_fully_tracked_has_no_untracked_warning(sl, web):
    assert "untracked" not in {f.gate for f in _check(sl, web.index)}
    deck = web.index.parent
    _git(deck, "init", "-q")
    _git(deck, "add", "-A")
    _git(deck, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "deck")
    assert "untracked" not in {f.gate for f in _check(sl, web.index)}


@needs_browser
def test_a_value_with_no_data_behind_it_blocks(sl, web, gates):
    found = _check(sl, web(CLAIM, CLAIM + '<p data-value="results.nothing"></p>'))
    assert ("BLOCK", "script") in gates(found)


@needs_browser
def test_an_em_dash_blocks(sl, web, gates):
    found = _check(sl, web(CLAIM, CLAIM + "<p>before — after</p>"))
    assert ("BLOCK", "em-dash") in gates(found)


@needs_browser
def test_a_network_dependency_warns(sl, web, gates):
    link = '<link rel="stylesheet" href="https://example.invalid/font.css">'
    found = _check(sl, web('<link rel="stylesheet" href="deck.css">', link))
    assert ("WARN", "offline") in gates(found)


@needs_browser
def test_data_no_slide_binds_warns_with_its_path(sl, web, gates):
    """A figure left in the data file is published with the deck though no slide shows it."""
    web("    total: 1761,", "    total: 1761,\n    withheld: { early: 0.4 },", "data/deck-data.js")
    found = _check(sl, web.index)
    assert ("WARN", "unbound-data") in gates(found)
    (finding,) = [f for f in found if f.gate == "unbound-data"]
    assert "results.withheld" in finding.message
    assert "results.failShare" not in finding.message


@needs_browser
def test_a_binding_the_deck_drops_still_counts(sl, web, gates):
    """A data-if block that is false leaves the page, but its bindings are still the deck's."""
    web("    total: 1761,", "    total: 1761,\n    withheld: { early: 0.4 },", "data/deck-data.js")
    gone = '<p id="gone" data-source="results.withheld"></p><script>gone.remove()</script>'
    found = _check(sl, web(CLAIM, CLAIM + gone))
    assert ("WARN", "unbound-data") not in gates(found)


@needs_browser
def test_a_hidden_slide_does_not_bind_its_data(sl, web, gates):
    """reveal.js removes a data-visibility="hidden" slide, so its numbers are shown nowhere."""
    web("    total: 1761,", "    total: 1761,\n    withheld: { early: 0.4 },", "data/deck-data.js")
    cut = (
        '<section data-visibility="hidden"><h2>Cut</h2>'
        '<p data-value="results.withheld.early"></p></section>'
    )
    found = _check(sl, web("</section>", "</section>\n" + cut))
    assert ("WARN", "unbound-data") in gates(found)


@needs_browser
def test_a_reveal_attribute_naming_a_key_is_not_a_binding(sl, web, gates):
    web("    total: 1761,", "    total: 1761,\n    withheld: { early: 0.4 },", "data/deck-data.js")
    found = _check(sl, web("<section", '<section data-state="results"', "index.html"))
    assert ("WARN", "unbound-data") in gates(found)


@needs_browser
def test_a_key_outside_ascii_resolves_as_the_deck_reads_it(sl, web, gates):
    web("    total: 1761,", '    total: 1761,\n    "taux échec": 0.4,', "data/deck-data.js")
    found = _check(sl, web(CLAIM, CLAIM + '<p data-value="results.taux échec"></p>'))
    assert ("WARN", "unbound-data") not in gates(found)


@needs_browser
def test_data_that_throws_when_read_leaves_the_check_standing(sl, web, gates):
    getter = "    total: 1761,\n    get broken() { throw new Error('boom'); },"
    web("    total: 1761,", getter, "data/deck-data.js")
    found = _check(sl, web.index)
    assert ("WARN", "unbound-data") in gates(found)
    assert all(f.severity != "ERROR" for f in found), [str(f) for f in found]


@needs_browser
def test_binding_a_parent_binds_everything_under_it(sl, web, gates):
    web("    total: 1761,", "    total: 1761,\n    withheld: { early: 0.4 },", "data/deck-data.js")
    found = _check(sl, web(CLAIM, CLAIM + '<div data-source="results.withheld" hidden></div>'))
    assert ("WARN", "unbound-data") not in gates(found)


@needs_browser
def test_text_past_the_slide_edge_warns(sl, web, gates):
    wide = '<p style="width:2400px">[a line far wider than the slide]</p>'
    found = _check(sl, web(CLAIM, CLAIM + wide))
    assert ("WARN", "overflow") in gates(found)


@needs_browser
def test_content_past_the_edge_on_a_phone_blocks_at_both_widths(sl, web, gates):
    wide = '<div style="width:900px;height:20px;background:#000">[wider than a phone]</div>'
    found = _check(sl, web(CLAIM, CLAIM + wide))
    assert ("BLOCK", "phone-clip") in gates(found)
    clip = [f.message for f in found if f.gate == "phone-clip"]
    assert any("390px" in m for m in clip) and any("360px" in m for m in clip)


@needs_browser
def test_small_text_warns_on_desktop_and_phone(sl, web, gates):
    found = _check(sl, web(CLAIM, CLAIM + '<p style="font-size:11px">[fine print]</p>'))
    assert {("WARN", "small-text"), ("WARN", "phone")} <= gates(found)


@needs_browser
def test_motion_that_ignores_reduced_motion_warns(sl, web, gates):
    css = (STARTER / "deck.css").read_text()
    reduced = css[css.index("@media (prefers-reduced-motion") : css.index("@media print")]
    spin = "h2 { animation: spin 3s linear infinite; }\n@keyframes spin { to { opacity: 0.9; } }\n"
    web(reduced, spin, "deck.css")
    found = _check(sl, web.index)
    assert ("WARN", "motion") in gates(found)


@needs_browser
def test_interrupt_invite_blocks_a_web_deck_script(sl, web, gates):
    path = web(
        "One sentence on why this matters to the people in this room.]",
        "One sentence on why this matters. Please stop me any time with a question.]",
    )
    assert ("BLOCK", "interrupt-invite") in gates(_check(sl, path))


@needs_browser
def test_a_talk_slide_without_notes_warns(sl, web, gates):
    note = '<aside class="notes">[Here\'s the problem.'
    path = web(note, '<aside class="unused">[Here\'s the problem.')
    found = _check(sl, path)
    assert ("WARN", "no-notes") in gates(found)


def _contribution(found):
    return [f for f in found if f.gate == "contribution"]


@needs_browser
def test_the_starter_marks_its_contribution_slide(sl, web):
    assert _contribution(_check(sl, web.index)) == []


@needs_browser
def test_a_deck_with_no_contribution_slide_blocks(sl, web, gates):
    path = web("<section data-contribution>", "<section>")
    found = _check(sl, path)
    assert ("BLOCK", "contribution") in gates(found)
    assert sl.verdict(found)[0] != 0


@needs_browser
def test_a_contribution_slide_after_the_opening_blocks(sl, web):
    start = web.index.read_text().index("<section data-contribution>")
    text = web.index.read_text()
    end = text.index("</section>", start) + len("</section>\n\n")
    block = text[start:end]
    web.index.write_text(text[:start] + text[end:])
    web(
        '<section data-chapter="4 · What\'s next">',
        block + '<section data-chapter="4 · What\'s next">',
    )
    found = _contribution(_check(sl, web.index))
    assert len(found) == 1 and "move it to slide" in found[0].message


@needs_browser
def test_a_contribution_slide_without_notes_blocks(sl, web):
    note = '<aside class="notes">[Here\'s what we did:'
    path = web(note, '<aside class="unused">[Here\'s what we did:')
    found = _contribution(_check(sl, path))
    assert len(found) == 1 and "no script" in found[0].message


@needs_browser
def test_two_contribution_slides_block(sl, web):
    path = web(
        '<section data-chapter="1 · The problem">',
        '<section data-contribution data-chapter="1 · The problem">',
    )
    found = _contribution(_check(sl, path))
    assert len(found) == 1 and "one slide states it" in found[0].message


def _conclusion(found):
    return [f for f in found if f.gate == "conclusion"]


CONCLUSION = "<section data-conclusion>"
CLOSING = '<section class="closing">'


def test_the_conclusion_sits_right_before_the_closing_slide(sl):
    assert sl.conclusion_findings([(11, "Checks that can fail are the ones to trust")], 12) == []


@pytest.mark.parametrize("number", [1, 3, 10, 13])
def test_a_conclusion_anywhere_else_blocks(sl, number):
    found = sl.conclusion_findings([(number, "The point")], 12)
    assert [(f.severity, f.slide) for f in found] == [("BLOCK", number)]
    assert "right before the closing slide (slide 12" in found[0].message


def test_no_conclusion_and_two_conclusions_block(sl):
    none = sl.conclusion_findings([], 12)
    assert [f.severity for f in none] == ["BLOCK"] and "no slide" in none[0].message
    two = sl.conclusion_findings([(11, "A"), (14, "B")], 12)
    assert [f.severity for f in two] == ["BLOCK"] and "sums up" in two[0].message


def test_the_placement_message_names_why_the_last_slide_closes(sl):
    found = sl.conclusion_findings([(5, "The point")], 12, divider=False)
    assert "none is titled Backup or Appendix" in found[0].message
    for number, last in ((1, 0), (1, 1), (12, 12)):
        found = sl.conclusion_findings([(number, "The point")], last)
        assert [f.severity for f in found] == ["BLOCK"]
        assert "no closing slide after it" in found[0].message


@pytest.mark.parametrize(
    "title",
    [
        "Conclusion",
        "conclusions",
        "Summary",
        "In summary:",
        "Summary and conclusions",
        "Conclusion and future work",
        "Key takeaways",
        "Conclusions & future work",
        "Conclusion / Future Work",
        "Summary and Outlook",
        "Concluding remarks",
        "Wrap-up",
        "Wrap up",
        "Recap",
        "Take-home message",
    ],
)
def test_a_topic_word_for_a_conclusion_title_warns(sl, title):
    found = sl.conclusion_findings([(11, title)], 12)
    assert [(f.severity, f.gate) for f in found] == [("WARN", "conclusion")]


@pytest.mark.parametrize(
    "title", ["Conclusions you can trust come from checks that fail", "Summary statistics lie"]
)
def test_a_claim_that_starts_with_a_topic_word_passes(sl, title):
    assert sl.conclusion_findings([(11, title)], 12) == []


def test_footnotes_on_most_talk_slides_are_reviewed(sl):
    assert sl.footnote_findings([2, 3, 4, 5, 6], 10) == []
    found = sl.footnote_findings([2, 3, 4, 5, 6, 7], 10)
    assert [(f.severity, f.gate) for f in found] == [("REVIEW", "footnotes")]
    assert "6 of 10" in found[0].message
    assert sl.footnote_findings([2], 1) == []


@needs_browser
def test_the_starter_ends_on_its_conclusion(sl, web):
    assert _conclusion(_check(sl, web.index)) == []


@needs_browser
def test_a_deck_with_no_conclusion_slide_blocks(sl, web, gates):
    found = _check(sl, web(CONCLUSION, "<section>"))
    assert ("BLOCK", "conclusion") in gates(found)
    assert sl.verdict(found)[0] == 2


@needs_browser
def test_a_conclusion_before_the_last_talk_slide_blocks(sl, web):
    text = web.index.read_text()
    start = text.index(CONCLUSION)
    end = text.index("</section>", start) + len("</section>\n\n")
    block = text[start:end]
    web.index.write_text(text[:start] + text[end:])
    web(
        '<section data-chapter="4 · What\'s next">',
        block + '<section data-chapter="4 · What\'s next">',
    )
    found = _conclusion(_check(sl, web.index))
    assert len(found) == 1 and found[0].severity == "BLOCK"
    assert "the conclusion slide is slide 10" in found[0].message


@needs_browser
def test_a_conclusion_after_the_closing_slide_blocks(sl, web):
    path = web(CONCLUSION, "<section>")
    text = path.read_text()
    closing = text.index(CLOSING)
    end = text.index("</section>", closing) + len("</section>")
    path.write_text(
        text[:closing]
        + text[closing:end].replace("<section ", "<section data-conclusion ", 1)
        + text[end:]
    )
    found = _conclusion(_check(sl, path))
    assert len(found) == 1 and "slide 12, and the talk has no closing slide" in found[0].message


@needs_browser
def test_two_conclusion_slides_block(sl, web):
    path = web(
        '<section data-chapter="4 · What\'s next">',
        '<section data-conclusion data-chapter="4 · What\'s next">',
    )
    found = _conclusion(_check(sl, path))
    assert {f.severity for f in found} == {"BLOCK"}
    assert any("on slides [10, 11]; one slide sums up the talk" in f.message for f in found)


@needs_browser
def test_a_conclusion_titled_conclusion_warns(sl, web):
    path = web(
        "<h2>[The main point again, in fresh words: one full sentence]</h2>", "<h2>Conclusions</h2>"
    )
    found = _conclusion(_check(sl, path))
    assert [(f.severity, f.slide) for f in found] == [("WARN", 11)]


@needs_browser
def test_a_conclusion_slide_in_the_backup_blocks(sl, web):
    path = web(CONCLUSION, "<section>")
    path = web('<section class="discussion"', '<section data-conclusion class="discussion"')
    found = _conclusion(_check(sl, path))
    assert len(found) == 1 and found[0].severity == "BLOCK" and found[0].slide == 14


@needs_browser
def test_footnotes_on_most_slides_are_reviewed_on_a_web_deck(sl, web, gates):
    assert ("REVIEW", "footnotes") not in gates(_check(sl, web.index))
    text = web.index.read_text()
    for kicker in ("2 · How it works", "3 · Where it stands", "4 · What's next"):
        text = text.replace(
            f'<span class="kicker">{kicker}</span>',
            f'<span class="kicker">{kicker}</span><p class="footnote">[Padding.]</p>',
        )
    web.index.write_text(text)
    assert ("REVIEW", "footnotes") in gates(_check(sl, web.index))


@needs_browser
@pytest.mark.usefixtures("never_starts")
def test_a_page_that_is_not_a_reveal_deck_is_unreadable(sl, tmp_path, gates):
    page = tmp_path / "page.html"
    page.write_text("<!doctype html><title>t</title><h1>Hello</h1>")
    assert ("ERROR", "unreadable") in gates(_check(sl, page))


@needs_browser
def test_render_writes_slides_phone_views_and_a_print_pdf(sl, web, tmp_path):
    out = tmp_path / "render"
    assert sl.render(web.index, out) == 0
    count = len(sl.html_slides(web.index))
    assert len(sorted(out.glob("slide-*.png"))) == count
    assert len(sorted(out.glob("phone-[0-9]*.png"))) == count
    pdf = out / "index.pdf"
    assert pdf.read_bytes()[:5] == b"%PDF-"


@needs_browser
@needs_poppler
def test_render_prints_one_pdf_page_per_slide(sl, web, tmp_path):
    out = tmp_path / "render"
    assert sl.render(web.index, out) == 0
    count = len(sl.html_slides(web.index))
    info = subprocess.run(["pdfinfo", str(out / "index.pdf")], capture_output=True, text=True)
    assert re.search(rf"Pages:\s+{count}\b", info.stdout)


@needs_browser
def test_pptx_exports_every_slide_as_a_picture_with_its_script(sl, web, tmp_path):
    from pptx import Presentation  # ty: ignore[import-not-found]
    from pptx.enum.shapes import MSO_SHAPE_TYPE  # ty: ignore[import-not-found]

    out = tmp_path / "deck.pptx"
    assert sl.pptx_html(web.index, out, tmp_path / "images") == 0
    expected = sl.html_slides(web.index)
    prs = Presentation(str(out))
    assert (prs.slide_width, prs.slide_height) == sl.SLIDE_EMU
    assert len(prs.slides) == len(expected)
    for number, (slide, (title, notes)) in enumerate(zip(prs.slides, expected, strict=True), 1):
        pictures = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
        assert len(pictures) == 1
        frame = (pictures[0].left, pictures[0].top, pictures[0].width, pictures[0].height)
        assert frame == (0, 0, *sl.SLIDE_EMU)
        heading = slide.shapes.title
        assert heading.text == (title or f"Slide {number}")
        assert heading.top + heading.height <= 0, "the title must sit off the slide"
        assert slide.notes_slide.notes_text_frame.text == notes
    assert len(list((tmp_path / "images").glob("slide-*.png"))) == len(expected)
    assert all("\n" not in s.shapes.title.text for s in prs.slides)
    for slide in prs.slides:
        pic = next(s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE)
        alt = pic._element.nvPicPr.cNvPr.get("descr")
        assert alt.startswith(slide.shapes.title.text.rstrip(".")[:20]), alt
        assert "\n" not in alt and len(alt) <= sl.ALT_MAX
    # The export passes the .pptx gates it can answer: a title and alt text on every slide.
    blocks = [f for f in sl.check(out) if f.severity == "BLOCK"]
    assert blocks == []


@pytest.mark.parametrize("name", ["export.pdf", "export"])
def test_pptx_writes_only_a_pptx(sl, web, tmp_path, name):
    with pytest.raises(SystemExit, match=r"must be a \.pptx"):
        sl.pptx_html(web.index, tmp_path / name)
    assert not (tmp_path / name).exists()


@pytest.mark.parametrize("where", ["same", "inside"])
def test_pptx_images_cannot_hold_the_pptx(sl, web, tmp_path, where):
    images = tmp_path / "out.pptx" if where == "same" else tmp_path / "images"
    target = images if where == "same" else images / "deck.pptx"
    with pytest.raises(SystemExit, match="cannot hold"):
        sl.pptx_html(web.index, target, images)
    assert not images.exists()


def test_pptx_refuses_a_target_under_a_file(sl, web, tmp_path):
    (tmp_path / "file").write_text("mine")
    with pytest.raises(SystemExit, match="is a file"):
        sl.pptx_html(web.index, tmp_path / "file" / "deck.pptx")
    assert (tmp_path / "file").read_text() == "mine"


@needs_browser
def test_pptx_images_refuse_a_folder_render_did_not_make(sl, web, tmp_path):
    images = tmp_path / "mine"
    images.mkdir()
    (images / "keep.txt").write_text("mine")
    with pytest.raises(SystemExit, match="not empty"):
        sl.pptx_html(web.index, tmp_path / "deck.pptx", images)
    assert (images / "keep.txt").read_text() == "mine"
    assert not (tmp_path / "deck.pptx").exists()


# ------------------------------------ images, contrast levels, notes, overflow --

PIXEL = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAICRAEAOw=="


@needs_browser
def test_a_slide_over_an_image_is_counted_unchecked_not_judged(sl, web, gates):
    """axe cannot see an image behind text; the slide must not pass or block on a guess."""
    section = (
        '<section data-chapter="1 · The problem">\n'
        '  <span class="kicker">1 · The problem</span>\n  <h2>[One concrete'
    )
    pictured = section.replace(
        "<section ", f'<section data-background-image="{PIXEL}" style="color:#ffffff" ', 1
    )
    found = _check(sl, web(section, pictured))
    assert ("BLOCK", "contrast") not in gates(found)
    unchecked = [f for f in found if f.gate == "contrast" and f.severity == "INFO"]
    assert unchecked and int(unchecked[0].message.split()[0]) > 29


@needs_browser
def test_aa_accepts_what_aaa_blocks_and_aaa_names_its_own_threshold(sl, web, gates):
    path = web(CLAIM, CLAIM + '<p style="color:#6b6b6b;font-size:20px">[grey line]</p>')
    assert ("BLOCK", "contrast") not in gates(_check(sl, path, level="AA"))
    blocks = [f for f in _check(sl, path) if f.gate == "contrast" and f.severity == "BLOCK"]
    assert blocks and "needs 7:1 (AAA)" in blocks[0].message


@needs_browser
def test_notes_in_data_notes_count(sl, web, gates):
    path = web(
        '<section data-chapter="2 · How it works">',
        '<section data-chapter="2 · How it works" data-notes="Spoken script here.">',
    )
    web(
        '<aside class="notes">[One sentence per step',
        '<aside class="unused">[One sentence per step',
    )
    assert ("WARN", "no-notes") not in gates(_check(sl, path))
    assert "Spoken script here." in sl.script(path)[1]


@needs_browser
def test_a_heading_inside_the_notes_is_not_the_title(sl, web, gates):
    path = web(CLAIM, '<aside class="notes"><h2>Only in the notes</h2></aside>')
    assert ("BLOCK", "no-title") in gates(_check(sl, path))


@needs_browser
def test_overflow_is_measured_against_the_canvas_on_a_stock_deck(sl, tmp_path, gates):
    """A stock deck sizes each section to its content, so the section is no frame."""
    shutil.copytree(STARTER / "vendor", tmp_path / "vendor")
    lines = "".join(f"<p>[line {n}]</p>" for n in range(30))
    deck = tmp_path / "stock.html"
    deck.write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>t</title>'
        '<link rel="stylesheet" href="vendor/reveal/reveal.css"></head><body>'
        '<div class="reveal"><div class="slides">'
        f'<section><h2>Opening</h2><aside class="notes">Hi.</aside></section>'
        f'<section><h2>Too long</h2>{lines}<aside class="notes">Read.</aside></section>'
        '</div></div><script src="vendor/reveal/reveal.js"></script>'
        "<script>Reveal.initialize({transition: 'none'});</script></body></html>"
    )
    found = _check(sl, deck)
    assert ("WARN", "overflow") in gates(found)
    assert any(f.gate == "overflow" and f.slide == 2 for f in found)


@needs_browser
def test_content_clipped_off_the_slide_is_still_reported(sl, web, gates):
    clipped = '<div style="overflow:hidden"><p style="width:2400px">[cut off]</p></div>'
    assert ("WARN", "overflow") in gates(_check(sl, web(CLAIM, CLAIM + clipped)))


@needs_browser
def test_motion_names_only_the_slide_that_moves(sl, web):
    css = (STARTER / "deck.css").read_text()
    reduced = css[css.index("@media (prefers-reduced-motion") : css.index("@media print")]
    spin = ".discussion h2 { animation: spin 3s linear infinite; }\n"
    web(reduced, spin + "@keyframes spin { to { opacity: 0.9; } }\n", "deck.css")
    motion = [f for f in _check(sl, web.index) if f.gate == "motion"]
    assert len(motion) == 1
    named = {int(n) for n in re.findall(r"\d+", motion[0].message.split("[")[1].split("]")[0])}
    # The spinning slide is named. Slides with nothing that moves are not; with the rule gone,
    # the starter's dots (6) and timeline (9) animate too, and a fragment's fade may still be
    # running when it is read.
    assert 14 in named and not named & {1, 2, 3, 5, 10, 11, 12, 13}


@needs_browser
@pytest.mark.usefixtures("never_starts")
def test_a_deck_that_never_starts_says_why(sl, web, gates):
    path = web(
        '(function () {\n  "use strict";',
        '(function () {\n  throw new Error("boom-before-init");',
        "deck.js",
    )
    found = _check(sl, path)
    assert ("ERROR", "unreadable") in gates(found)
    assert "boom-before-init" in found[0].message


@needs_browser
def test_empty_related_work_leaves_the_deck_running(sl, web, gates):
    data = (STARTER / "data" / "deck-data.js").read_text()
    works = data[data.index("    works: [") : data.index("    ],\n  },\n};")]
    found = _check(sl, web(works, "    works: [\n", "data/deck-data.js"))
    assert ("ERROR", "unreadable") not in gates(found)
    assert any(f.gate == "script" and "no works to draw" in f.message for f in found)


@needs_browser
def test_a_deck_with_no_slides_is_unreadable(sl, web, gates):
    text = web.index.read_text()
    body = text[text.index('<div class="slides">') + 20 : text.rindex("</div>\n</div>")]
    found = _check(sl, web(body, "\n"))
    assert ("ERROR", "unreadable") in gates(found)


@needs_browser
def test_a_missing_viewport_tag_is_a_phone_warning(sl, web):
    path = web('<meta name="viewport" content="width=device-width, initial-scale=1">', "")
    assert any(f.gate == "phone" and "viewport" in f.message for f in _check(sl, path))


@needs_browser
def test_figures_jargon_and_backup_from_work_on_a_web_deck(sl, web):
    path = web(CLAIM, CLAIM + "<p>[Gerrit] stopped 42% of them</p>")
    by = {(f.gate, f.slide) for f in _check(sl, path, jargon=("Gerrit",))}
    assert ("figures", 4) in by and ("jargon", 4) in by
    later = {(f.gate, f.slide) for f in _check(sl, path, jargon=("Gerrit",), backup_from=4)}
    assert not {("figures", 4), ("jargon", 4)} & later


def _stock(tmp_path, slides: str, config: str = "transition: 'none'") -> pathlib.Path:
    """A reveal.js deck with no starter CSS or JS: the vendored files and the given slides."""
    if not (tmp_path / "vendor").exists():
        shutil.copytree(STARTER / "vendor", tmp_path / "vendor")
    deck = tmp_path / "stock.html"
    deck.write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>t</title>'
        '<link rel="stylesheet" href="vendor/reveal/reveal.css"></head><body>'
        f'<div class="reveal"><div class="slides">{slides}</div></div>'
        '<script src="vendor/reveal/reveal.js"></script>'
        f"<script>Reveal.initialize({{{config}}});</script></body></html>"
    )
    return deck


OPENING = '<section><h2>Opening</h2><aside class="notes">Hi.</aside></section>'


@needs_browser
def test_a_section_with_its_own_background_is_measured_against_it(sl, web, gates):
    # The starter's ink passes on its own ground; on a section painted near-black it must fail,
    # which it can only do if the section's own background is what it is measured against.
    plain = '<section class="discussion"'
    white = '<section class="discussion" style="background:#ffffff"'
    assert ("BLOCK", "contrast") not in gates(_check(sl, web(plain, white)))
    black = web(white, '<section class="discussion" style="background:#14181f"')
    assert ("BLOCK", "contrast") in gates(_check(sl, black))


@needs_browser
def test_a_gradient_on_the_section_itself_is_unchecked(sl, web, gates):
    plain = '<section class="discussion"'
    painted = '<section class="discussion" style="background:linear-gradient(#000,#14181f)"'
    assert ("BLOCK", "contrast") not in gates(_check(sl, web(plain, painted)))


@needs_browser
def test_a_vertical_stack_keeps_phone_slides_aligned(sl, tmp_path):
    lines = "".join(f"<p>[line {n}]</p>" for n in range(30))
    deck = _stock(
        tmp_path,
        OPENING + '<section><section><h2>Top</h2><aside class="notes">a</aside></section>'
        f'<section><h2>Long</h2>{lines}<aside class="notes">b</aside></section></section>',
    )
    phone = [f for f in _check(sl, deck) if f.gate == "phone-clip"]
    assert phone and "slides [3]" in phone[0].message
    out = tmp_path / "render"
    sl.render(deck, out)
    assert len(list(out.glob("phone-[0-9]*.png"))) == 3


@needs_browser
def test_a_load_reveal_cancels_is_not_a_missing_file(sl, tmp_path, gates):
    (tmp_path / "frame.html").write_text("<!doctype html><title>f</title><p>frame")
    deck = _stock(
        tmp_path,
        OPENING + '<section data-background-iframe="frame.html"><h2>Framed</h2>'
        '<aside class="notes">x</aside></section>'
        '<section><h2>After</h2><aside class="notes">y</aside></section>',
    )
    assert ("BLOCK", "asset") not in gates(_check(sl, deck))


@needs_browser
def test_render_on_a_deck_with_no_slides_exits_cleanly(sl, tmp_path):
    out = tmp_path / "render"
    with pytest.raises(SystemExit, match="no slides"):
        sl.render(_stock(tmp_path, ""), out)
    assert not out.exists()


@needs_browser
def test_small_text_scales_with_the_deck_canvas(sl, tmp_path):
    big = _stock(
        tmp_path,
        OPENING + '<section><h2>Big canvas</h2><p style="font-size:21px">[fine print]</p>'
        '<aside class="notes">x</aside></section>',
        "transition: 'none', width: 1920, height: 1080",
    )
    small = [f for f in _check(sl, big) if f.gate == "small-text"]
    assert small and "1920x1080 canvas" in small[0].message


@needs_browser
def test_screen_reader_only_text_is_not_overflow(sl, web, gates):
    hidden = (
        '<span style="position:absolute;left:-10000px;width:1px;height:1px;overflow:hidden">'
        "[for screen readers]</span>"
    )
    found = _check(sl, web(CLAIM, CLAIM + hidden))
    assert ("WARN", "overflow") not in gates(found)


@needs_browser
@pytest.mark.usefixtures("never_starts")
def test_a_module_deck_is_told_to_set_window_reveal(sl, tmp_path):
    deck = _stock(tmp_path, OPENING)
    text = deck.read_text().replace(
        "<script>Reveal.initialize", "<script>const R = Reveal; Reveal = undefined; R.initialize"
    )
    deck.write_text(text)
    found = _check(sl, deck)
    assert found[0].gate == "unreadable" and "window.Reveal" in found[0].message


def test_the_pin_guard_reads_skill_templates_at_any_depth(tmp_path):
    guard = ROOT / "scripts" / "check_action_pins.sh"
    (tmp_path / "scripts").mkdir()
    shutil.copy(guard, tmp_path / "scripts")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    shutil.copy(ROOT / ".github" / "workflows" / "docs.yml", tmp_path / ".github" / "workflows")
    run = lambda: subprocess.run(  # noqa: E731
        ["bash", str(tmp_path / "scripts" / "check_action_pins.sh")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run().returncode == 0, "no skill templates must pass"
    deep = tmp_path / "plugins" / "p" / "skills" / "s" / "templates" / "a" / "b"
    deep.mkdir(parents=True)
    template = (STARTER.parent / "pages.yml").read_text()
    (deep / "x.yaml").write_text(template)
    assert run().returncode == 0
    pin = re.search(r"deploy-pages@([0-9a-f]{40})", template)
    assert pin, "pages.yml no longer pins deploy-pages"
    sha = pin.group(1)
    (deep / "x.yaml").write_text(template.replace(sha, "1" * 40))
    done = run()
    assert done.returncode == 1 and "x.yaml" in done.stderr


@needs_browser
@pytest.mark.usefixtures("never_starts")
def test_render_on_a_page_that_is_not_a_deck_leaves_no_marker(sl, tmp_path):
    page = tmp_path / "page.html"
    page.write_text("<!doctype html><title>t</title><h1>Hello</h1>")
    out = tmp_path / "render"
    with pytest.raises(SystemExit, match=r"not a reveal\.js deck"):
        sl.render(page, out)
    assert not out.exists()


@needs_browser
def test_render_refuses_a_folder_it_did_not_make(sl, web, tmp_path):
    out = tmp_path / "theirs"
    out.mkdir()
    (out / "keep.png").write_bytes(b"x")
    with pytest.raises(SystemExit, match="not empty"):
        sl.render(web.index, out)
    assert (out / "keep.png").exists()


# ----------------------------- see-through sections, clipped text, phone start --


@needs_browser
def test_a_see_through_section_is_blended_over_the_slide_colour(sl, tmp_path, gates):
    deck = _stock(
        tmp_path,
        OPENING + '<section data-background-color="#000000" '
        'style="background:rgba(255,255,255,0.2);color:#eeeeee"><h2>Over black</h2>'
        '<aside class="notes">x</aside></section>',
    )
    assert ("BLOCK", "contrast") not in gates(_check(sl, deck))


@needs_browser
def test_clipped_screen_reader_text_is_skipped_but_off_slide_text_is_not(sl, web, gates):
    hidden = (
        '<span style="position:absolute;width:1px;height:1px;overflow:hidden;'
        'clip:rect(0 0 0 0);white-space:nowrap"><strong>[a long phrase for screen readers'
        " only, wider than anything]</strong></span>"
    )
    assert ("WARN", "overflow") not in gates(_check(sl, web(CLAIM, CLAIM + hidden)))
    parked = '<p style="position:absolute;left:-400px;top:200px">[parked off the slide]</p>'
    assert ("WARN", "overflow") in gates(_check(sl, web(hidden, parked)))


@needs_browser
@pytest.mark.usefixtures("never_starts")
def test_a_deck_that_starts_only_on_wide_screens_names_the_phone(sl, tmp_path):
    deck = _stock(tmp_path, OPENING)
    deck.write_text(
        deck.read_text().replace(
            "<script>Reveal.initialize", "<script>if (innerWidth > 600) Reveal.initialize"
        )
    )
    found = _check(sl, deck)
    phone = [f for f in found if f.gate == "unreadable"]
    assert phone and "started on the desktop but not on a phone" in phone[0].message


# ---------------------------------- script reading, spills, alt text, PDF notes --


@needs_browser
def test_the_script_reads_the_starter_from_reveal(sl):
    code, out = sl.script(STARTER / "index.html")
    assert code == 0
    assert "## 4. [Claim headline: one full sentence the figure proves]" in out
    assert "Walk the figure left to right" in out
    _, backup = out.split("# Backup slides")
    assert "## 13. Backup slides" in backup


@needs_browser
def test_the_script_reads_notes_as_the_speaker_view_does(sl, tmp_path):
    deck = _stock(
        tmp_path,
        '<section data-notes="From the attribute."><h2>Line<br>break</h2>'
        '<aside class="notes">From the aside.</aside></section>'
        '<section><h2>Markup</h2><aside class="notes"><p>First sentence.</p><p>Second.</p>'
        "<ul><li>one</li><li>two</li></ul>Line<br>break</aside></section>"
        '<section data-visibility="hidden"><h2>Hidden</h2></section>'
        '<section><section><h2>Top</h2><aside class="notes">a</aside></section>'
        '<section><h2>Below</h2><aside class="notes">b</aside></section></section>',
    )
    slides = sl.html_slides(deck)
    assert [t for t, _ in slides] == ["Line break", "Markup", "Top", "Below"]
    assert slides[0][1] == "From the attribute."
    lines = [ln.strip() for ln in slides[1][1].splitlines() if ln.strip()]
    assert lines == ["First sentence.", "Second.", "one", "two", "Line", "break"]
    assert slides[3][1] == "b"


@needs_browser
def test_a_section_inside_slide_content_is_named(sl, tmp_path, gates):
    """reveal.js turns the slide into a vertical stack; the check says so instead of hiding it."""
    deck = _stock(
        tmp_path,
        OPENING + '<section><h2>Columns</h2><div><section class="col">left</section>'
        '<section class="col">right</section></div><aside class="notes">x</aside></section>',
    )
    found = _check(sl, deck)
    assert ("WARN", "nested-section") in gates(found)


@needs_browser
def test_a_clipped_shape_that_spills_is_still_overflow(sl, web, gates):
    card = '<div style="clip-path:inset(0 round 12px);width:1700px">[a card too wide]</div>'
    assert ("WARN", "overflow") in gates(_check(sl, web(CLAIM, CLAIM + card)))


@needs_browser
@pytest.mark.usefixtures("never_starts")
def test_a_phone_failure_is_not_blamed_on_files_missing_everywhere(sl, tmp_path):
    deck = _stock(tmp_path, OPENING.replace("</h2>", '</h2><img src="gone.png" alt="gone">'))
    deck.write_text(
        deck.read_text().replace(
            "<script>Reveal.initialize", "<script>if (innerWidth > 600) Reveal.initialize"
        )
    )
    phone = [f for f in _check(sl, deck) if f.gate == "unreadable"]
    assert phone and "started on the desktop but not on a phone" in phone[0].message
    assert "gone.png" not in phone[0].message


@needs_browser
def test_pptx_alt_text_carries_the_body_and_skips_web_only_text(sl, web, tmp_path):
    from pptx import Presentation  # ty: ignore[import-not-found]
    from pptx.enum.shapes import MSO_SHAPE_TYPE  # ty: ignore[import-not-found]

    index = web(
        CLAIM, CLAIM + '<p>Body sentence one.</p><p class="web-only">Hover for a summary.</p>'
    )
    out = tmp_path / "deck.pptx"
    sl.pptx_html(index, out)
    alts = [
        s._element.nvPicPr.cNvPr.get("descr")
        for slide in Presentation(str(out)).slides
        for s in slide.shapes
        if s.shape_type == MSO_SHAPE_TYPE.PICTURE
    ]
    hit = [a for a in alts if "Body sentence one." in a]
    assert len(hit) == 1 and hit[0].startswith("[Claim headline")
    assert not any("Hover for a summary" in a for a in alts)


def _pdf_text(pdf: pathlib.Path) -> str:
    return subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout


@needs_browser
@needs_poppler
def test_pdf_has_one_vector_page_per_slide_with_text_and_working_links(sl, web, tmp_path):
    index = web(
        CLAIM,
        CLAIM
        + '<p>Body sentence one.</p><p class="web-only">Hover for a summary.</p>'
        + '<p><a href="https://example.test/paper">the paper</a> <a href="#/agenda">agenda</a></p>',
    )
    web(
        "<section>\n  <h2>[What we will cover]",
        '<section id="agenda">\n  <h2>[What we will cover]',
    )
    out = tmp_path / "deck.pdf"
    assert sl.pdf_html(index, out) == 0
    data = out.read_bytes()
    assert data[:5] == b"%PDF-" and not out.with_name("deck.pdf.partial").exists()
    count = len(sl.html_slides(index))
    info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
    assert re.search(rf"Pages:\s+{count}\b", info)
    text = _pdf_text(out)
    assert "Body sentence one." in text and "Hover for a summary" not in text
    # A link to an external page and one to a slide by id, both live in the PDF.
    assert b"/URI (https://example.test/paper)" in data
    assert b"/Dest /agenda" in data


@needs_browser
@needs_poppler
@pytest.mark.parametrize("show", [None, "true", '"separate-page"'])
def test_pdf_leaves_the_speaker_notes_out_whatever_the_deck_configures(sl, web, tmp_path, show):
    index = web.index
    if show is not None:
        web("Reveal.initialize({", f"Reveal.initialize({{ showNotes: {show},", "deck.js")
    out = tmp_path / "deck.pdf"
    assert sl.pdf_html(index, out) == 0
    assert "Walk the figure" not in _pdf_text(out)
    info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
    assert re.search(rf"Pages:\s+{len(sl.html_slides(index))}\b", info)


# Each way a deck can turn reveal.js's notes on: at start, as a page of its own, or later.
SHOW_NOTES = {
    "start": [("deck.js", "Reveal.initialize({", "Reveal.initialize({ showNotes: true,")],
    "separate-page": [
        ("deck.js", "Reveal.initialize({", 'Reveal.initialize({ showNotes: "separate-page",')
    ],
    "configure": [
        (
            "deck.js",
            "if (!phone) buildRail(chs);",
            "if (!phone) buildRail(chs);\n    Reveal.configure({ showNotes: true });",
        )
    ],
    # A module deck: reveal.js loaded as CommonJS, window.Reveal set only once it is ready.
    "module-late": [
        (
            "index.html",
            '<script src="vendor/reveal/reveal.js"></script>',
            "<script>window.exports = {}; window.module = {exports: window.exports};</script>"
            '<script src="vendor/reveal/reveal.js"></script>'
            "<script>window.RevealModule = module.exports;"
            " delete window.module; delete window.exports;</script>",
        ),
        ("deck.js", '"use strict";', '"use strict";\n  const Reveal = window.RevealModule;'),
        ("deck.js", "Reveal.initialize({", "Reveal.initialize({ showNotes: true,"),
        ("deck.js", "}).then(() => {", "}).then(() => {\n    window.Reveal = Reveal;"),
    ],
}


def _pictures(folder):
    return [p.read_bytes() for p in sorted(folder.glob("slide-*.png"))]


@needs_browser
@pytest.mark.parametrize("how", sorted(SHOW_NOTES))
def test_render_and_pptx_pictures_leave_the_speaker_notes_out(sl, web, tmp_path, how):
    clean_render, clean_pptx = tmp_path / "clean-render", tmp_path / "clean-images"
    assert sl.render(web.index, clean_render) == 0
    assert sl.pptx_html(web.index, tmp_path / "clean.pptx", clean_pptx) == 0
    for name, old, new in SHOW_NOTES[how]:
        web(old, new, name)
    noted_render, noted_pptx = tmp_path / "render", tmp_path / "images"
    assert sl.render(web.index, noted_render) == 0
    out = tmp_path / "deck.pptx"
    assert sl.pptx_html(web.index, out, noted_pptx) == 0
    # The pictures are the same pixels as a deck that never asked for notes.
    assert _pictures(noted_render) == _pictures(clean_render)
    assert _pictures(noted_pptx) == _pictures(clean_pptx)
    from pptx import Presentation  # ty: ignore[import-not-found]

    # The script still reaches PowerPoint's notes, where the presenter reads it.
    notes = [s.notes_slide.notes_text_frame.text for s in Presentation(str(out)).slides]
    assert notes == [n for _, n in sl.html_slides(web.index)]


@needs_browser
def test_an_export_leaves_a_deck_without_notes_as_it_started(sl, web):
    # reveal.js's configure restarts autoSlide, so an export must not call it on this deck.
    web("Reveal.initialize({", "Reveal.initialize({ autoSlide: 400,", "deck.js")
    web("}).then(() => {", "}).then(() => {\n    Reveal.toggleAutoSlide(false);", "deck.js")
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            page, _ = sl._open_export(browser, web.index, sl.SCREEN)
            page.wait_for_timeout(1200)
            assert page.evaluate("Reveal.isAutoSliding()") is False
            assert page.evaluate("Reveal.getIndices().h") == 0
        finally:
            browser.close()


@needs_browser
@needs_poppler
def test_pdf_shows_each_slide_fully_built_whatever_the_deck_configures(sl, web, tmp_path):
    web("pdfSeparateFragments: false,", "", "deck.js")
    index = web(CLAIM, CLAIM + '<p class="fragment">first</p><p class="fragment">second</p>')
    out = tmp_path / "deck.pdf"
    sl.pdf_html(index, out)
    info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
    assert re.search(rf"Pages:\s+{len(sl.html_slides(index))}\b", info)
    assert "first" in _pdf_text(out) and "second" in _pdf_text(out)


@needs_browser
@needs_poppler
def test_pdf_keeps_text_pinned_to_the_bottom_of_a_slide(sl, web, tmp_path):
    css = web.index.parent / "deck.css"
    css.write_text(
        css.read_text()
        + ".reveal .slides section { height: 100%; } .footnote { position: absolute; bottom: 0; }"
    )
    out = tmp_path / "deck.pdf"
    sl.pdf_html(web.index, out)
    assert "Hover or tab to a dot" in _pdf_text(out)


@pytest.mark.parametrize("name", ["export.pptx", "export"])
def test_pdf_writes_only_a_pdf(sl, web, tmp_path, name):
    with pytest.raises(SystemExit, match=r"must be a \.pdf"):
        sl.pdf_html(web.index, tmp_path / name)
    assert not (tmp_path / name).exists()


def test_pdf_refuses_a_folder_and_a_target_under_a_file(sl, web, tmp_path):
    (tmp_path / "folder.pdf").mkdir()
    with pytest.raises(SystemExit, match="is a folder"):
        sl.pdf_html(web.index, tmp_path / "folder.pdf")
    (tmp_path / "file").write_text("mine")
    with pytest.raises(SystemExit, match="is a file"):
        sl.pdf_html(web.index, tmp_path / "file" / "deck.pdf")
    assert (tmp_path / "file").read_text() == "mine"


def test_pdf_exports_only_a_web_deck(sl, tmp_path):
    (tmp_path / "deck.pdf").write_bytes(b"%PDF-")
    with pytest.raises(SystemExit, match="web deck"):
        sl.pdf_html(tmp_path / "deck.pdf", tmp_path / "out.pdf")


def test_alt_text_is_cut_at_a_word(sl):
    alt = sl._alt_text("Title", "word " * 1000, 1)
    assert len(alt) <= sl.ALT_MAX and alt.endswith("word\u2026")
    assert sl._alt_text("", "", 3) == "Slide 3"


@needs_browser
@pytest.mark.parametrize(
    ("viewport_tag", "width", "sideways"),
    [(True, 1000, True), (True, 300, False), (False, 300, False), (False, 1500, False)],
)
def test_the_sideways_check_fires_only_when_a_phone_pans(sl, viewport_tag, width, sideways):
    """A page with a viewport tag and content wider than the phone pans; a page without one is
    zoomed out to fit, so it does not."""
    from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]

    meta = "<meta name=viewport content='width=device-width,initial-scale=1'>" * viewport_tag
    page_html = f"<!doctype html><head>{meta}</head><body><div style='width:{width}px'>x</div>"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport=sl.PHONE, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.set_content(page_html)
        assert page.evaluate(sl._SIDEWAYS) is sideways
        browser.close()


def _title_art(web):
    """Replace the starter's placeholder illustration with a real picture."""
    web(
        '<figure class="title-art" data-placeholder>',
        '<figure class="title-art">',
    )


def _recolour(web):
    web("--paper: #ffffff;", "--paper: #fdf6ea;", "deck.css")
    web("--ours: #3b2f8f;", "--ours: #7a2405;", "deck.css")


def _own_look(found):
    return [f for f in found if f.gate == "own-look"]


@needs_browser
def test_own_look_clears_once_the_colours_and_the_art_are_the_talks_own(sl, web):
    _title_art(web)
    _recolour(web)
    assert _own_look(_check(sl, web.index)) == []


@needs_browser
def test_own_look_reviews_a_deck_that_kept_the_starter_colours(sl, web):
    _title_art(web)
    found = _own_look(_check(sl, web.index))
    assert len(found) == 1 and "starter's colours" in found[0].message


@needs_browser
def test_own_look_reviews_a_placeholder_and_a_title_slide_with_no_picture(sl, web):
    _recolour(web)
    found = _own_look(_check(sl, web.index))
    assert len(found) == 1 and "placeholder" in found[0].message and found[0].slide == 1
    text = web.index.read_text()
    web.index.write_text(
        re.sub(r'<figure class="title-art".*?</figure>', "", text, count=1, flags=re.S)
    )
    found = _own_look(_check(sl, web.index))
    assert len(found) == 1 and "no picture" in found[0].message


@needs_browser
def test_own_look_does_not_count_a_small_picture_as_the_illustration(sl, web):
    _recolour(web)
    index = web(
        '<figure class="title-art" data-placeholder>',
        '<figure class="title-art" style="width:100px;height:100px">',
    )
    assert any("no picture" in f.message for f in _own_look(_check(sl, index)))


DARK_DECK = ".reveal-viewport, html, body { background-color: #101418 !important; }"


@needs_browser
def test_a_mostly_dark_deck_warns_and_allow_dark_clears_it(sl, web, gates):
    (web.index.parent / "deck.css").write_text(
        (web.index.parent / "deck.css").read_text() + DARK_DECK
    )
    assert ("WARN", "dark-slides") in gates(_check(sl, web.index))
    assert ("WARN", "dark-slides") not in gates(_check(sl, web.index, allow_dark=True))


@needs_browser
def test_a_dark_title_and_closing_slide_are_part_of_a_talks_identity(sl, web, gates):
    (web.index.parent / "deck.css").write_text(
        (web.index.parent / "deck.css").read_text()
        + "section.title-slide, section.closing { background-color: #101418; }"
    )
    assert ("WARN", "dark-slides") not in gates(_check(sl, web.index))


@pytest.mark.parametrize(
    "grounds, closing, allow, blocks",
    [
        ([], 5, False, False),
        ([(2, None), (3, None)], 9, False, False),
        ([(2, "111111"), (3, "ffffff"), (4, "ffffff")], 9, False, False),
        ([(2, "111111"), (3, "111111"), (4, "ffffff")], 9, False, True),
        ([(2, "111111"), (3, "111111"), (4, "ffffff")], 9, True, False),
        # The closing slide never counts, and half is not most.
        ([(2, "111111"), (3, "ffffff"), (4, "111111")], 4, False, False),
        # A picture slide stays a talk slide but is never dark: one dark among pictures is no flag.
        ([(2, None), (3, "111111")], 9, False, False),
        ([(2, None), (3, None), (4, None), (5, None), (6, "111111")], 9, False, False),
        ([(2, None), (3, "111111"), (4, "111111")], 9, False, True),
    ],
)
def test_dark_findings_at_the_boundaries(sl, grounds, closing, allow, blocks):
    assert bool(sl.dark_findings(grounds, closing, allow)) is blocks


def test_starter_tokens_read_the_starter(sl):
    tokens = dict(sl.starter_tokens())
    assert set(tokens) == set(sl.LOOK_TOKENS)
    assert all(v.startswith("#") and v == v.lower() for v in tokens.values())


@needs_browser
def test_the_rail_keeps_its_function_whatever_its_look(sl, web):
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            page, _ = sl._open(browser, web.index, sl.CANVAS)
            page.evaluate("Reveal.slide(3)")
            rail = page.evaluate(
                """() => {
                const read = (b) => { const s = getComputedStyle(b);
                  return [s.fontWeight, s.borderBottomColor, b.tagName]; };
                const on = document.querySelector('.rail button[aria-current="step"]');
                const off = document.querySelector('.rail button[aria-current="false"]');
                return {on: read(on), off: read(off), radius: getComputedStyle(off).borderRadius};
            }"""
            )
        finally:
            browser.close()
    assert rail["on"][2] == "BUTTON"
    # The current chapter differs in weight and underline, not just text colour.
    assert rail["on"][0] != rail["off"][0] and rail["on"][1] != rail["off"][1]
    assert rail["radius"] == "0px"


def test_the_rail_has_a_44px_target_on_touch():
    css = (STARTER / "deck.css").read_text()
    assert re.search(r"pointer: coarse\)\s*\{\s*\.rail button \{ min-height: 44px", css)


@pytest.mark.parametrize(
    "colours, published",
    [
        (["#7a2405", "#c4512b", "#edaa8e"], 7.6),
        (["#6a1b6e", "#e66100", "#33bbee"], 20.7),
    ],
)
def test_palette_reproduces_the_published_scores(sl, colours, published):
    # talks#92 printed these two closest-pair distances for its old and new failure colours.
    scores = sl.palette_scores(colours, sl.ROOM_LIGHT)
    assert min(v[0] for v in scores.values()) == pytest.approx(published, abs=0.05)
    assert set(scores) == {"normal", "protanomaly", "deuteranomaly", "tritanomaly"}


def test_palette_flags_a_pale_mark_and_scores_a_lit_room(sl, capsys):
    assert sl.palette("#33bbee,#1b1b1b", "#ffffff", 0.3) == 0
    out = capsys.readouterr().out
    assert "#33bbee" in out and "pale: give it a darker outline" in out
    assert "#1b1b1b" in out and out.count("pale:") == 1
    # Room light lowers every contrast; a mark with no room light keeps its screen ratio.
    assert sl._lit_contrast("#1b1b1b", "#ffffff", 0.3) < sl.contrast("1b1b1b", "ffffff")
    assert sl._lit_contrast("#1b1b1b", "#ffffff", 0.0) == pytest.approx(
        sl.contrast("1b1b1b", "ffffff")
    )


@pytest.mark.parametrize(
    "colours, ground, room",
    [
        ("#ffffff", "#ffffff", 0.3),
        ("#ffffff,#ffffff", "#ffffff", 0.3),
        ("red,#000000", "#ffffff", 0.3),
        ("#abc,#000000", "#ffffff", 0.3),
        ("#ffffff,#000000", "#000000,#111111", 0.3),
        ("#ffffff,#000000", "#ffffff", -0.1),
        ("#ffffff,#000000", "#ffffff", 1.5),
    ],
)
def test_palette_refuses_bad_input(sl, colours, ground, room):
    with pytest.raises(SystemExit):
        sl.palette(colours, ground, room)


def test_the_starter_carries_no_forge_look():
    css = (STARTER / "deck.css").read_text().lower()
    for word in ("marcellus", "marble", "forge", "greek", "upper-roman", "niche"):
        assert word not in css, word
    assert not list((STARTER / "fonts").glob("*marcellus*"))
    assert not list((STARTER / "fonts").glob("OFL-Marcellus*"))


GROUND_CSS = [
    (
        ".reveal-viewport, body { background: transparent !important; }"
        " html { background: #101418; }",
        True,
    ),
    ("section { background-color: rgba(0, 0, 0, 0.2); }", False),
    ("section { background-color: rgba(0, 0, 0, 0.9); }", True),
    ("section { background-image: linear-gradient(#000000, #101010); }", True),
    ("section { background-image: linear-gradient(#ffffff, #f0f0f0); }", False),
    # Half white over black is mid grey, which reads light: a transparent stop adds no black.
    (
        ".reveal-viewport, body { background: transparent !important; }"
        " html { background: #000000; }"
        " section { background-image: linear-gradient(#ffffff, rgba(0, 0, 0, 0)); }",
        False,
    ),
]


@needs_browser
@pytest.mark.parametrize("css, dark", GROUND_CSS)
def test_dark_slides_composites_the_whole_background_stack(sl, web, gates, css, dark):
    (web.index.parent / "deck.css").write_text((web.index.parent / "deck.css").read_text() + css)
    assert (("WARN", "dark-slides") in gates(_check(sl, web.index))) is dark


@needs_browser
def test_dark_slides_reads_a_full_bleed_dark_child(sl, web, gates):
    text = web.index.read_text().replace(
        '<aside class="notes">', '<div class="bleed"></div><aside class="notes">'
    )
    web.index.write_text(text)
    (web.index.parent / "deck.css").write_text(
        (web.index.parent / "deck.css").read_text()
        + ".bleed { position: absolute; inset: 0; background: #101418; }"
    )
    assert ("WARN", "dark-slides") in gates(_check(sl, web.index))


PIXEL = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChw"
    "GA60e6kgAAAABJRU5ErkJggg=="
)


@needs_browser
@pytest.mark.parametrize(
    "picture",
    [
        f'<img class="bleed" src="{PIXEL}" alt="">',
        '<svg class="bleed" viewBox="0 0 10 10" role="img" aria-label="art"><rect width="10" '
        'height="10"/></svg>',
    ],
)
def test_dark_slides_does_not_read_a_full_bleed_picture(sl, web, gates, picture):
    text = web.index.read_text().replace(
        '<aside class="notes">',
        f'{picture}<aside class="notes">',
    )
    web.index.write_text(text)
    (web.index.parent / "deck.css").write_text(
        (web.index.parent / "deck.css").read_text()
        + ".bleed { position: absolute; inset: 0; width: 100%; height: 100%; }"
        + DARK_DECK
    )
    assert ("WARN", "dark-slides") not in gates(_check(sl, web.index))


@needs_browser
@pytest.mark.parametrize(
    "kind",
    ["data-background", "css-section", "css-child"],
)
def test_own_look_counts_a_background_illustration(sl, web, kind):
    _recolour(web)
    text = re.sub(
        r'<figure class="title-art".*?</figure>', "", web.index.read_text(), count=1, flags=re.S
    )
    web.index.write_text(text)
    if kind == "data-background":
        web(
            '<section class="title-slide">',
            f'<section class="title-slide" data-background-image="{PIXEL}">',
        )
    elif kind == "css-section":
        (web.index.parent / "deck.css").write_text(
            (web.index.parent / "deck.css").read_text()
            + f'.title-slide {{ background-image: url("{PIXEL}"); }}'
        )
    else:
        web(
            '<aside class="notes">[Hi,',
            '<div style="position:absolute;right:0;top:0;width:400px;height:400px;'
            f'background-image:url({PIXEL})"></div><aside class="notes">[Hi,',
        )
    assert _own_look(_check(sl, web.index)) == []


@needs_browser
def test_own_look_copes_with_a_percent_slide_height(sl, web):
    _title_art(web)
    _recolour(web)
    web("height: phone ? 860 : 720 }", 'height: "100%" }', "deck.js")
    assert _own_look(_check(sl, web.index)) == []


# ------------------------------------------------------------------------- balance --

NOTE = '<aside class="notes">n</aside>'
HIGH = '<p style="margin-top:0">One short line.</p>'
# Slides 4 to 11 of the starter, inserted before its first chapter slide; one more after the
# backup divider.
PROBE = '<section class="probe">'
PROBES = {
    # None of these is content: a ground behind the whole slide, a tall wrapper painted only
    # with a transparent border, and screen-reader text clipped to 1px low on the slide.
    4: f"{PROBE}<h2>Probe: high</h2>"
    '<div style="position:absolute;inset:0;z-index:-1;background:#f4f4f4"></div>'
    f'<div style="height:470px;border:2px solid transparent">{HIGH}</div>'
    '<span style="position:absolute;top:560px;width:1px;height:1px;overflow:hidden;'
    'clip:rect(0 0 0 0)">screen reader text that wraps one word to a line</span>'
    f"{NOTE}</section>",
    5: f'{PROBE}<h2>Probe: full</h2><div class="card" style="height:470px"><b>Full</b></div>'
    f"{NOTE}</section>",
    6: '<section class="probe" data-balance="top">'
    f"<h2>Probe: high on purpose</h2>{HIGH}{NOTE}</section>",
    7: f"{PROBE}<h2>Probe: foot</h2>{HIGH}"
    f'<p class="footnote" style="position:absolute;bottom:500px">Source.</p>{NOTE}</section>',
    8: f'{PROBE}<h2>Probe: small</h2><p style="margin-top:220px">One short line.</p>'
    f"{NOTE}</section>",
    # A footnote in the flow is content, not the foot.
    9: f"{PROBE}<h2>Probe: footnote in flow</h2>{HIGH}"
    f'<p class="footnote" style="position:static;margin:0">Source.</p>{NOTE}</section>',
    # A title no one can see gives no band to measure.
    10: f'{PROBE}<h2 style="visibility:hidden">Probe: hidden title</h2>{HIGH}{NOTE}</section>',
    # A footnote laid out in the flow at the bottom is the foot, as a pinned one is.
    11: f"{PROBE}<h2>Probe: footnote at the foot</h2>{HIGH}"
    f'<p class="footnote" style="position:static;margin:auto 0 0">Source.</p>{NOTE}</section>',
}
BACKUP_PROBE = f"{PROBE}<h2>Probe: backup high</h2>{HIGH}</section>"


@pytest.fixture(scope="module")
def balanced(sl, tmp_path_factory):
    """The starter with the probe slides added, checked once: findings by slide number."""
    deck = tmp_path_factory.mktemp("balance") / "deck"
    shutil.copytree(STARTER, deck)
    index = deck / "index.html"
    # The probes measure the checker, so the starter's centring is turned off on them.
    css = deck / "deck.css"
    css.write_text(css.read_text() + "\n.probe > .slide-body { margin-block: 0 !important; }\n")
    text = index.read_text()
    first = '<section data-chapter="1 · The problem">'
    text = text.replace(first, "\n".join(PROBES.values()) + "\n" + first, 1)
    discussion = '<section class="discussion"'
    assert discussion in text
    text = text.replace(discussion, BACKUP_PROBE + "\n" + discussion, 1)
    index.write_text(text)
    found = _check(sl, index)
    by_slide: dict[int | None, set[tuple[str, str]]] = {}
    for f in found:
        by_slide.setdefault(f.slide, set()).add((f.severity, f.gate))
    return found, by_slide


def _balance_gates(by_slide, number):
    return {g for g in by_slide.get(number, set()) if g[1] in ("top-heavy", "sparse")}


@needs_browser
def test_a_top_heavy_slide_blocks_with_its_numbers(balanced):
    found, by_slide = balanced
    assert _balance_gates(by_slide, 4) == {("BLOCK", "top-heavy")}
    message = next(f.message for f in found if f.gate == "top-heavy" and f.slide == 4)
    assert re.search(r"empty band below the content = \d+% of the space under the title", message)


@needs_browser
def test_a_slide_filled_to_its_foot_passes_balance(balanced):
    assert _balance_gates(balanced[1], 5) == set()


@needs_browser
def test_data_balance_top_silences_top_heavy(balanced):
    assert _balance_gates(balanced[1], 6) == set()


@needs_browser
def test_a_pinned_footnote_ends_the_band_for_top_heavy(balanced):
    # The same short body blocks on slide 4; a footnote pinned just under it closes the band.
    assert not {g for g in _balance_gates(balanced[1], 7) if g[1] == "top-heavy"}


@needs_browser
def test_a_footnote_in_the_flow_is_body_not_the_foot_for_top_heavy(balanced):
    assert _balance_gates(balanced[1], 9) == {("BLOCK", "top-heavy")}


@needs_browser
def test_a_footnote_in_the_flow_at_the_foot_ends_the_band_for_top_heavy(balanced):
    assert _balance_gates(balanced[1], 11) == {("BLOCK", "top-heavy")}


@needs_browser
def test_a_slide_with_no_visible_title_is_not_judged_for_balance(balanced):
    assert _balance_gates(balanced[1], 10) == set()


@needs_browser
def test_small_centred_content_is_reviewed_as_sparse(balanced):
    assert _balance_gates(balanced[1], 8) == {("REVIEW", "sparse")}


@needs_browser
def test_top_heavy_backup_slides_are_reviewed_in_one_line(sl, balanced):
    found, _ = balanced
    backups = [f for f in found if f.gate == "top-heavy" and f.slide is None]
    assert [f.severity for f in backups] == ["REVIEW"]
    assert re.search(r"backup slides whose content ends high .*: \d+ \(\d+%\)", backups[0].message)
    assert sl.verdict(backups)[0] == 0


@needs_browser
def test_a_pinned_footnote_above_the_title_still_judges_balance(sl, web):
    # A footnote pinned above the title leaves no band to that footnote, so the slide is still
    # measured against the slide's bottom rather than skipped silently.
    css = web.index.parent / "deck.css"
    css.write_text(css.read_text() + "\n.probe > .slide-body { margin-block: 0 !important; }\n")
    first = '<section data-chapter="1 · The problem">'
    slide = (
        f"{PROBE}<h2>Probe: high footnote</h2>{HIGH}"
        f'<p class="footnote" style="position:absolute;bottom:650px">Source.</p>{NOTE}'
        "</section>\n"
    )
    found = _check(sl, web(first, slide + first))
    assert any(f.gate == "top-heavy" and f.severity == "BLOCK" and f.slide == 4 for f in found), (
        found
    )


@needs_browser
def test_a_footnote_pinned_just_under_the_title_still_judges_balance(sl, web):
    # A footnote pinned below the title yet above the body leaves no body box above it, so the
    # slide is still measured against its bottom instead of returning null from _BALANCE.
    css = web.index.parent / "deck.css"
    css.write_text(css.read_text() + "\n.probe > .slide-body { margin-block: 0 !important; }\n")
    first = '<section data-chapter="1 · The problem">'
    slide = (
        f"{PROBE}<h2>Probe: footnote under title</h2>{HIGH}"
        f'<p class="footnote" style="position:absolute;top:115px;bottom:auto">Source.</p>{NOTE}'
        "</section>\n"
    )
    found = _check(sl, web(first, slide + first))
    assert any(f.gate == "top-heavy" and f.severity == "BLOCK" and f.slide == 4 for f in found), (
        found
    )


@needs_browser
def test_the_starter_slides_around_the_probes_are_not_top_heavy(balanced):
    found, _ = balanced
    high = sorted(f.slide for f in found if f.gate == "top-heavy" and f.slide)
    assert high == [4, 9, 11], high


SHAPES = (
    "<section><section><h2>Stack top</h2><p>One line.</p>{n}</section>"
    "<section><h2>Stack below</h2><p>One line.</p>{n}</section></section>"
    '<section><h2>Picture</h2><img alt="a box" width="300" height="150" src="{pixel}">{n}</section>'
    "<section><h2>Notes first</h2>{n}<p>One line.</p></section>"
    "<section><h3>A small title</h3><p>One line.</p>{n}</section>"
    '<section><h2>Short</h2><p>One line.</p><p class="footnote">Source.</p>{n}</section>'
    '<section><h2>Tall</h2><div class="card tall" style="box-sizing:border-box;height:540px">'
    "<b>Tall</b></div>"
    '<p class="footnote">Source.</p>{n}</section>'
    '<section><h2>Stretch</h2><p>One line.</p><img class="r-stretch" alt="stretched" src="{pixel}">'
    "{n}</section>"
    '<section><h2>Helpers</h2><div class="r-stack"><p class="s1">A</p><p class="s2">B</p></div>'
    '<div class="r-hstack"><p class="hs1">C</p><p class="hs2">D</p></div>{n}</section>'
)


@needs_browser
def test_the_starter_centres_every_slide_shape_under_its_title(sl, web):
    # Slides 4 to 10 sit centred: two in a vertical stack, a bare image, notes before the body, an
    # h3 title, a short body over a footnote, and a body tall enough to overlap a footnote pinned
    # over it; reveal.js's layout helpers keep working.
    pixel = (
        "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='300' height='150'%3E"
        "%3Crect width='300' height='150' fill='%23999'/%3E%3C/svg%3E"
    )
    first = '<section data-chapter="1 · The problem">'
    path = web(first, SHAPES.format(n=NOTE, pixel=pixel) + first)
    box = (
        "(q) => { const r = document.querySelector(q).getBoundingClientRect();"
        " const k = Reveal.getScale();"
        " const f = document.querySelector('.reveal .slides').getBoundingClientRect();"
        " return [(r.left - f.left) / k, (r.top - f.top) / k, (r.right - f.left) / k,"
        " (r.bottom - f.top) / k]; }"
    )
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            page, _ = sl._open(browser, path, sl.CANVAS)
            page.add_style_tag(content=sl._STILL)
            for i in range(3, 10):
                page.evaluate(sl._READ_SLIDE, i)
                m = page.evaluate(sl._BALANCE, i)
                assert m is not None and m["title"] < 200, (i + 1, m)
                gaps = sl.balance_gaps(m)
                assert gaps is not None and abs(gaps["above"] - gaps["below"]) < 0.05, (i + 1, gaps)
            page.evaluate(sl._READ_SLIDE, 5)
            left, _, right, _ = page.evaluate(box, 'img[alt="a box"]')
            assert round(right - left) == 300
            page.evaluate(sl._READ_SLIDE, 9)
            tall = page.evaluate(box, ".card.tall")
            note = page.evaluate(box, "section.present .footnote")
            assert note[1] >= tall[3] and note[3] <= 721, (tall, note)
            assert abs(page.evaluate(sl._BALANCE, 9)["foot"] - note[1]) < 1
            page.evaluate(sl._READ_SLIDE, 10)
            _, top, _, bottom = page.evaluate(box, 'img[alt="stretched"]')
            assert bottom - top > 400
            page.evaluate(sl._READ_SLIDE, 11)
            s1, s2 = page.evaluate(box, ".s1"), page.evaluate(box, ".s2")
            c, d = page.evaluate(box, ".hs1"), page.evaluate(box, ".hs2")
            # r-stack lays its children over one another; r-hstack puts them side by side.
            mid = lambda r: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)  # noqa: E731
            assert all(abs(a - b) < 1 for a, b in zip(mid(s1), mid(s2), strict=True))
            assert d[0] >= c[2] and abs(c[1] - d[1]) < 1
        finally:
            browser.close()


# Each pinned footnote's bottom less its slide's bottom, on screen and in the print layout.
_FOOT_GAPS = """(print) => [...document.querySelectorAll('.reveal .slides section')]
  .filter((s) => s.querySelector(':scope > .footnote')
    && (print || s.classList.contains('present')))
  .map((s) => s.querySelector(':scope > .footnote').getBoundingClientRect().bottom
    - (print ? s.getBoundingClientRect().bottom
       : document.querySelector('.reveal .slides').getBoundingClientRect().top
         + Reveal.getConfig().height * Reveal.getScale()))"""


@needs_browser
def test_the_starter_keeps_its_footnotes_at_the_bottom_on_screen_and_in_print(sl, web):
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            page, _ = sl._open(browser, web.index, sl.CANVAS)
            count = page.evaluate(sl._COUNT)
            noted = 0
            for i in range(count):
                page.evaluate(sl._READ_SLIDE, i)
                gaps = page.evaluate(_FOOT_GAPS, False)
                assert all(abs(g) < 1 for g in gaps), (i + 1, gaps)
                noted += len(gaps)
            assert noted >= 4
            printed = sl._open_print(browser, web.index, count).evaluate(_FOOT_GAPS, True)
            assert len(printed) == noted and all(abs(g) < 1 for g in printed), printed
        finally:
            browser.close()


# Shapes the balance layer leaves unwrapped or high, and a tall body over a pinned back link.
MORE_SHAPES = (
    '<section><img alt="untitled" width="400" height="200" src="{pixel}">{n}</section>'
    "<section><header><h2>Header title</h2></header><p>One line.</p>{n}</section>"
    '<section><h2>Stretch pair</h2><img alt="beside" width="200" height="100" src="{pixel}">'
    '<img class="r-stretch" alt="big" src="{pixel}">{n}</section>'
    '<section><h2>Back</h2><div class="card back-body" style="box-sizing:border-box;'
    'height:540px"><b>Tall</b></div><p class="back"><a href="#/">Back</a></p>{n}</section>'
    # A tall body over a footnote on a stacked slide far from the opening one.
    "<section><section><h2>Far stack</h2><p>One line.</p>{n}</section>"
    '<section><h2>Far stack foot</h2><div class="card stack-body" style="box-sizing:border-box;'
    'height:540px"><b>Tall</b></div><p class="footnote">Source.</p>{n}</section></section>'
    # Kept high: its margins must collapse as they do on a plain slide.
    '<section data-balance="top"><h2>Kept high</h2><p style="margin-top:30px">One line.</p>'
    "{n}</section>"
    # Kept high with a footnote: the footnote still stays pinned at the bottom.
    '<section data-balance="top"><h2>High foot</h2><p>One line.</p>'
    '<p class="footnote">Source.</p>{n}</section>'
)
PIXEL_SVG = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='300' height='150'%3E"
    "%3Crect width='300' height='150' fill='%23999'/%3E%3C/svg%3E"
)
# Whether a slide keeps its body high (data-balance="top"), and every element in it, in document
# order, as [x, y, w, h] from the slide's top left with whether it sits in the slide's .slide-body;
# the wrapper itself is left out.
_GEOMETRY = """(s) => { const o = s.getBoundingClientRect();
  const k = Reveal.isPrintView() ? 1 : Reveal.getScale();
  return [s.getAttribute('data-balance') === 'top',
    [...s.querySelectorAll('*')].filter((e) => !e.matches('.slide-body'))
      .map((e) => { const r = e.getBoundingClientRect();
        return [[(r.left - o.left) / k, (r.top - o.top) / k, r.width / k, r.height / k],
                !!e.closest('.slide-body')]; })]; }"""


# Shapes that resolve against the slide itself: the wrapper changes them (traps.md), so they are
# held only on the phone, which is never wrapped.
PARENT_SHAPES = (
    '<section><h2>Percent</h2><div style="height:50%;background:#eeeeee">Half</div>{n}</section>'
    '<section><h2>Oversized</h2><img alt="huge" width="1800" height="1200" src="{pixel}">'
    "{n}</section>"
    '<section><h2>Child rule</h2><ul class="kid"><li>One</li></ul>{n}</section>'
)
SHAPES_CSS = (
    "\n.reveal .slides > section > .back { position: absolute; bottom: 0; left: 8px; margin: 0; }"
    "\n.reveal .slides section > ul.kid { margin-left: 77px; }\n"
)


def _shapes_deck(root: pathlib.Path, balanced: bool, parent: bool = False) -> pathlib.Path:
    deck = root / ("on" if balanced else "off")
    shutil.copytree(STARTER, deck)
    first = '<section data-chapter="1 · The problem">'
    index = deck / "index.html"
    shapes = (SHAPES + MORE_SHAPES + (PARENT_SHAPES if parent else "")).format(
        n=NOTE, pixel=PIXEL_SVG
    )
    index.write_text(index.read_text().replace(first, shapes + first, 1))
    css = deck / "deck.css"
    css.write_text(css.read_text() + SHAPES_CSS)
    if not balanced:
        js = deck / "deck.js"
        text = js.read_text()
        for old, new in (
            ("  if (!phone) wrapBodies();\n", ""),
            (
                "  document.fonts.ready.then(reserveFootnotes);",
                '  document.documentElement.dataset.layout = "fit";',
            ),
        ):
            assert old in text
            text = text.replace(old, new, 1)
        js.write_text(text)
    return index


_WRAPPED = "document.querySelectorAll('.slide-body').length"


def _geometry(sl, browser, index: pathlib.Path, view: str) -> tuple[list, int, list[float]]:
    """_GEOMETRY of every slide, read on the desktop, on a phone, or in the print layout, how many
    .slide-body wrappers the page holds, and (in print) each footnote's gap to its page bottom."""
    if view == "print":
        count = sl._open(browser, index, sl.CANVAS)[0].evaluate(sl._COUNT)
        page = sl._open_print(browser, index, count)
        return (
            page.evaluate(f"() => __deckSlides().map({_GEOMETRY})"),
            page.evaluate(_WRAPPED),
            page.evaluate(_FOOT_GAPS, True),
        )
    phone = view == "phone"
    extra = {"is_mobile": True, "has_touch": True} if phone else {}
    page, _ = sl._open(browser, index, sl.PHONE if phone else sl.CANVAS, **extra)
    page.add_style_tag(content=sl._ALL_FRAGMENTS if phone else sl._STILL)
    out = []
    for i in range(page.evaluate(sl._COUNT)):
        page.evaluate(sl._SCROLL_TO if phone else sl._READ_SLIDE, i)
        out.append(page.evaluate(f"(i) => ({_GEOMETRY})(__deckSlides()[i])", i))
    return out, page.evaluate(_WRAPPED), []


@needs_browser
def test_print_keeps_one_page_per_slide_with_shapes_sized_against_the_slide(sl, tmp_path):
    # Wrapped in print, a percent height or an oversized image resolves against the body; the
    # PDF must still give each slide one page (pdf_html raises on a page count that differs).
    deck = _shapes_deck(tmp_path, True, parent=True)
    index = deck if deck.suffix == ".html" else deck / "index.html"
    assert sl.pdf_html(index, tmp_path / "shapes.pdf") == 0


def _body_shifts(on: list, off: list, active: bool) -> tuple[list[float | None], int]:
    """Compare balanced (`on`) vs unbalanced (`off`) geometry per slide; return per-slide shifts."""
    assert len(on) == len(off)
    per_slide: list[float | None] = []
    moved = 0
    for number, ((high, a), (_, b)) in enumerate(zip(on, off, strict=True), 1):
        assert len(a) == len(b), number
        shifts: list[float] = []
        for (ra, in_body), (rb, _) in zip(a, b, strict=True):
            d = [x - y for x, y in zip(ra, rb, strict=True)]
            if in_body and active and not high:
                assert abs(d[0]) < 0.6 and abs(d[2]) < 0.6 and abs(d[3]) < 0.6, (number, d)
                if rb[2] or rb[3]:  # an SVG <defs> part has no box to move
                    shifts.append(d[1])
            else:
                assert all(abs(v) < 0.6 for v in d), (number, ra, rb)
        assert not shifts or max(shifts) - min(shifts) < 1, (number, min(shifts), max(shifts))
        did_move = bool(shifts) and abs(shifts[0]) >= 1
        moved += did_move
        per_slide.append(shifts[0] if shifts else None)
    return per_slide, moved


@needs_browser
@pytest.mark.parametrize("view", ["desktop", "phone", "print"])
def test_the_balance_layout_moves_only_the_slide_body(sl, tmp_path, view):
    # The starter with every slide shape, with and without the balance layer: nothing moves but
    # the body of a wrapped slide on desktop and in print, and that body moves as one block. The
    # phone view also holds shapes that resolve against the slide itself. In print, each body's
    # offset matches the screen's and every footnote sits at its slide's bottom.
    parent = view == "phone"
    on_deck = _shapes_deck(tmp_path, True, parent)
    off_deck = _shapes_deck(tmp_path, False, parent)
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            on, wrapped, on_feet = _geometry(sl, browser, on_deck, view)
            off, _, off_feet = _geometry(sl, browser, off_deck, view)
            if view == "print":
                scr_on, _, _ = _geometry(sl, browser, on_deck, "desktop")
                scr_off, _, _ = _geometry(sl, browser, off_deck, "desktop")
        finally:
            browser.close()
    # Only the phone view is never wrapped.
    assert wrapped > 0 if view != "phone" else wrapped == 0
    if view == "print":
        for label, gaps in (("on", on_feet), ("off", off_feet)):
            assert len(gaps) >= 7 and all(abs(g) < 1 for g in gaps), (label, gaps)
    shifts, moved = _body_shifts(on, off, active=view != "phone")
    if view == "print":
        scr_shifts, _ = _body_shifts(scr_on, scr_off, active=True)
        for number, (p_shift, s_shift) in enumerate(zip(shifts, scr_shifts, strict=True), 1):
            assert (p_shift is None) == (s_shift is None), (number, p_shift, s_shift)
            if p_shift is not None and s_shift is not None:
                assert abs(p_shift - s_shift) < 0.6, (number, p_shift, s_shift)
    assert moved >= (5 if view != "phone" else 0)


@needs_browser
def test_print_slide_height_follows_a_changed_canvas(sl, web):
    # deck.css reads the printed slide's height from deck.js's canvas (--slide-h), so a deck
    # 800px tall prints 800px slides with the footnote at the bottom, not a copied 720.
    index = web("height: phone ? 860 : 720 }", "height: phone ? 860 : 800 }", "deck.js")
    count = len(sl.html_slides(index))
    measure = """(s) => {
      const sr = s.getBoundingClientRect();
      const fr = s.querySelector(':scope > .footnote').getBoundingClientRect();
      return {secH: sr.height, footGap: sr.bottom - fr.bottom};
    }"""
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            prt = sl._open_print(browser, index, count)
            slides = prt.evaluate(
                "() => __deckSlides().map((s, i) => s.querySelector(':scope > .footnote') ? i : -1)"
                ".filter((i) => i >= 0)"
            )
            boxes = [prt.evaluate(f"(i) => ({measure})(__deckSlides()[i])", i) for i in slides]
        finally:
            browser.close()
    assert boxes
    for box in boxes:
        assert abs(box["secH"] - 800) < 0.6, boxes
        assert box["footGap"] < 1, boxes


@needs_browser
@needs_poppler
def test_print_a_wrapping_title_with_a_tall_figure_stays_one_page_and_matches_screen(
    sl, web, tmp_path
):
    first = '<section data-chapter="1 · The problem">'
    wrapping = (
        "<section>"
        "<h2>This is a long wrapping three line title that pushes the heading height up across "
        "three full lines before a tall figure and a footnote</h2>"
        '<div class="figure"><div style="width:100%;height:430px;background:#e8ebef">Fig'
        "</div></div>"
        '<p class="footnote">First line of footnote.<br>Second line of footnote.</p>'
        f"{NOTE}</section>\n"
    )
    index = web(first, wrapping + first)
    out = tmp_path / "wrapping.pdf"
    assert sl.pdf_html(index, out) == 0
    count = len(sl.html_slides(index))
    info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
    assert re.search(rf"Pages:\s+{count}\b", info), info

    measure = """(s) => {
      const k = Reveal.isPrintView() ? 1 : Reveal.getScale();
      const sr = s.getBoundingClientRect();
      const br = s.querySelector(':scope > .slide-body').getBoundingClientRect();
      const fr = s.querySelector(':scope > .footnote').getBoundingClientRect();
      return {
        secH: sr.height / k,
        bodyCenter: ((br.top + br.bottom) / 2 - sr.top) / k,
        footGap: (sr.bottom - fr.bottom) / k,
      };
    }"""
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            scr, _ = sl._open(browser, index, sl.CANVAS)
            scr.add_style_tag(content=sl._STILL)
            scr.evaluate(sl._READ_SLIDE, 3)
            s_box = scr.evaluate(f"() => ({measure})(__deckSlides()[3])")
            prt = sl._open_print(browser, index, count)
            p_box = prt.evaluate(f"() => ({measure})(__deckSlides()[3])")
        finally:
            browser.close()
    assert abs(p_box["secH"] - s_box["secH"]) < 0.6, (p_box, s_box)
    assert abs(p_box["bodyCenter"] - s_box["bodyCenter"]) < 0.6, (p_box, s_box)
    assert abs(p_box["footGap"]) < 1, p_box


@needs_browser
def test_a_tall_body_clears_its_pinned_foot(sl, tmp_path):
    with sl._playwright()() as pw:
        browser = sl._launch(pw)
        try:
            page, _ = sl._open(browser, _shapes_deck(tmp_path, True), sl.CANVAS)
            page.add_style_tag(content=sl._STILL)
            # reveal.js still hides a slide far from the one shown, wrapped or not.
            assert page.evaluate("getComputedStyle(__deckSlides().at(-1)).display") == "none"
            number = page.evaluate(
                "__deckSlides().findIndex((s) => s.querySelector(':scope > .back'))"
            )
            page.evaluate(sl._READ_SLIDE, number)
            body = page.evaluate("document.querySelector('.back-body').getBoundingClientRect()")
            back = page.evaluate(
                "document.querySelector('.present > .back').getBoundingClientRect()"
            )
            assert back["top"] >= body["bottom"], (body, back)
            # A stacked slide, measured while reveal.js still hid its stack.
            number = page.evaluate(
                "__deckSlides().findIndex((s) => s.querySelector('.stack-body'))"
            )
            page.evaluate(sl._READ_SLIDE, number)
            body = page.evaluate("document.querySelector('.stack-body').getBoundingClientRect()")
            note = page.evaluate(
                "document.querySelector('section.present > .footnote').getBoundingClientRect()"
            )
            assert note["top"] >= body["bottom"], (body, note)
            room = page.evaluate(
                "getComputedStyle(document.querySelector('.stack-body').closest('section'))"
                ".getPropertyValue('--foot-room')"
            )
            assert room.strip().endswith("px") and float(room.strip()[:-2]) > 16, room
        finally:
            browser.close()


@needs_browser
def test_a_centred_stock_deck_is_sparse_not_top_heavy(sl, tmp_path):
    # reveal.js's center option leaves the same margin above the title and below the line.
    deck = _stock(
        tmp_path,
        OPENING + f"<section><h2>Centred</h2>{HIGH}{NOTE}</section>"
        f"<section><h2>Thanks</h2>{NOTE}</section>",
    )
    found = _check(sl, deck)
    assert {(f.severity, f.gate, f.slide) for f in found if f.gate in ("top-heavy", "sparse")} == {
        ("REVIEW", "sparse", 2)
    }


@needs_browser
def test_balance_waits_for_a_deck_that_fits_its_slides_late(sl, tmp_path):
    # The body grows to fill the slide 3s after load, then the page marks its layout final.
    grow = (
        "<script>setTimeout(() => { const b = document.querySelector('.slide-body');"
        " b.style.height = '560px'; b.style.background = '#eeeeee';"
        " document.documentElement.dataset.layout = 'fit'; }, 3000);</script>"
    )
    deck = _stock(
        tmp_path,
        OPENING + f'<section><h2>Late</h2><div class="slide-body">{HIGH}</div>{NOTE}</section>'
        f"<section><h2>Thanks</h2>{NOTE}</section>{grow}",
        config="transition: 'none', center: false",
    )
    assert not [f for f in _check(sl, deck) if f.gate == "top-heavy"]


def _measured(boxes, title=100, foot=700, balance=None, lift=0):
    return {
        "title": title,
        "foot": foot,
        "lift": lift,
        "balance": balance,
        "boxes": boxes,
    }


def _balance(sl, boxes, number=3, in_backup=False, **kw):
    found = sl.balance_findings([(number, _measured(boxes, **kw), in_backup)], last_main=9)
    return [(f.severity, f.gate) for f in found]


def test_balance_blocks_an_empty_band_across_the_slide(sl):
    # Below = 370/600: the whole body ends high.
    assert _balance(sl, [[0, 120, 1000, 330]]) == [("BLOCK", "top-heavy")]


def test_balance_at_the_band_threshold_passes(sl):
    # Below = 240/600 = 0.40 exactly, and every column ends at the same line.
    assert _balance(sl, [[0, 120, 1000, 460]]) == []


def test_balance_blocks_a_short_column_beside_a_tall_one(sl):
    # Whole body: 180/600 = 0.30 below; the right column leaves 400/600.
    found = sl.balance_findings(
        [(3, _measured([[0, 120, 500, 520], [500, 120, 1000, 300]]), False)], last_main=9
    )
    assert [(f.severity, f.gate) for f in found] == [("BLOCK", "top-heavy")]
    assert "shortest column = 67%" in found[0].message
    assert "below all content: 30%" in found[0].message


def test_balance_passes_a_short_column_when_the_body_reaches_the_foot(sl):
    # The right column leaves 400/600, but the whole body leaves only 150/600 = 0.25.
    assert _balance(sl, [[0, 120, 500, 550], [500, 120, 1000, 300]]) == []


def test_balance_ignores_a_box_that_only_grazes_a_column(sl):
    # The tall box reaches 10px into the last strip (250 wide); the short box owns it.
    assert _balance(sl, [[0, 120, 760, 540], [760, 120, 1000, 300]]) == [("BLOCK", "top-heavy")]


def test_balance_passes_centred_content_and_reviews_it_as_sparse(sl):
    # 200 above, 300 below: below is not twice above; the body fills 100/600.
    assert _balance(sl, [[0, 300, 1000, 400]]) == [("REVIEW", "sparse")]


def test_balance_at_twice_the_gap_above_passes_top_heavy(sl):
    # 150 above, 300 below: exactly twice; fill 150/600 = 0.25, so sparse.
    assert _balance(sl, [[0, 250, 1000, 400]]) == [("REVIEW", "sparse")]


def test_balance_at_the_sparse_threshold_passes(sl):
    # 0 above, 300 below at 0.5 is top-heavy, so centre it: 150 above and below, fill 0.5.
    assert _balance(sl, [[0, 250, 1000, 550]]) == []


def test_balance_skips_the_title_the_closing_slide_and_an_opt_out(sl):
    high = [[0, 120, 1000, 330]]
    assert _balance(sl, high, number=1) == []
    assert _balance(sl, high, number=9) == []
    assert _balance(sl, high, balance="top") == []
    assert _balance(sl, high, balance="centre") == [("BLOCK", "top-heavy")]


def test_balance_fails_when_no_judgeable_slide_was_measured(sl):
    # A slide with nothing under a title (a divider) has no reading and is not a miss.
    assert sl.balance_findings([(1, None, False), (2, None, False), (3, None, False)], 3) == []
    empty_band = sl.balance_findings(
        [(1, None, False), (2, _measured([]), False), (3, None, False)], last_main=3
    )
    assert [(f.severity, f.gate) for f in empty_band] == [("BLOCK", "top-heavy")]
    assert sl.balance_findings([(1, None, False), (2, None, False)], last_main=2) == []
    opted_out = _measured([[0, 120, 1000, 330]], balance="top")
    assert sl.balance_findings([(1, None, False), (2, opted_out, False), (3, None, False)], 3) == []


def test_balance_reviews_a_backup_slide_and_skips_its_sparse(sl):
    assert _balance(sl, [[0, 120, 1000, 330]], in_backup=True) == [("REVIEW", "top-heavy")]
    found = sl.balance_findings(
        [(3, _measured([[0, 120, 1000, 330]]), True), (4, _measured([[0, 120, 1000, 460]]), True)],
        last_main=2,
    )
    assert [(f.severity, f.slide) for f in found] == [("REVIEW", None)]
    assert "3 (62%)" in found[0].message and "4 (" not in found[0].message
    assert _balance(sl, [[0, 300, 1000, 400]], in_backup=True) == []


@needs_browser
def test_a_deck_of_title_divider_and_closing_is_not_top_heavy(sl, web):
    # A divider has no body under its title, so _BALANCE reads nothing; that is not a miss.
    divider = (
        '<section class="divider"><h2>Part one</h2>'
        '<aside class="notes">Part one.</aside></section>\n'
    )
    html = web.index.read_text()
    first = html.index("<section")
    nxt = html.index("<section", html.index("</section>", first))
    closing = html.index('<section class="closing">')
    web.index.write_text(html[:nxt] + divider + html[closing:])
    found = _check(sl, web.index)
    assert not [f for f in found if f.gate == "top-heavy"], found


def test_balance_reads_nothing_from_an_empty_band(sl):
    assert sl.balance_gaps(_measured([[0, 120, 1000, 330]], title=700, foot=700)) is None
    assert sl.balance_gaps(_measured([])) is None


def test_balance_reads_fill_against_the_lifted_slide(sl):
    # A 300px body in a 600px band fills half; with 100px lifted above and below, 300/700.
    assert sl.balance_gaps(_measured([[0, 250, 1000, 550]]))["fill"] == 0.5
    lifted = sl.balance_gaps(_measured([[0, 250, 1000, 550]], lift=100))
    assert lifted["fill"] == 300 / 700
    assert lifted["below"] == 150 / 600
