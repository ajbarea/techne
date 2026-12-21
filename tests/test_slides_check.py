"""Unit tests for graphe:slides' check gates and renderer choice.

Decks are built in-test as minimal OOXML packages: only the parts the checker
reads (presentation, slide, layout, master, notes and their rels). No Office
install and no pptx library is needed.
"""

from __future__ import annotations

import pathlib
import time
import xml.etree.ElementTree as ET
import zipfile

import pytest

ERROR, BLOCK, WARN, REVIEW, INFO = "ERROR", "BLOCK", "WARN", "REVIEW", "INFO"

_NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
EMU = 914400


def _rels(*entries: tuple[str, str, str]) -> str:
    body = "".join(
        f'<Relationship Id="{i}" Type="{_REL}/{t}" Target="{tg}"/>' for i, t, tg in entries
    )
    return f"<Relationships {_PKG}>{body}</Relationships>"


def _run(
    text: str,
    color: str | None = "111111",
    size: float | None = 20,
    bold: bool = False,
    font: str | None = "Calibri",
) -> str:
    attrs = (f' sz="{int(size * 100)}"' if size else "") + (' b="1"' if bold else "")
    fill = f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>' if color else ""
    latin = f'<a:latin typeface="{font}"/>' if font else ""
    return f'<a:r><a:rPr lang="en-US"{attrs}>{fill}{latin}</a:rPr><a:t>{text}</a:t></a:r>'


def _xfrm(x: float, y: float, w: float, h: float) -> str:
    return (
        f'<a:xfrm><a:off x="{int(x * EMU)}" y="{int(y * EMU)}"/>'
        f'<a:ext cx="{int(w * EMU)}" cy="{int(h * EMU)}"/></a:xfrm>'
    )


def title(text: str, color: str = "111111") -> str:
    # Attributes split across lines, as pptxgenjs writes them.
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="t"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph\n\t\t idx="100"\n\t\t type="title"\n\t\t/>'
        f"</p:nvPr></p:nvSpPr><p:spPr>{_xfrm(0.5, 0.5, 12, 1)}</p:spPr>"
        f"<p:txBody><a:bodyPr/><a:p>{_run(text, color, 32, True)}</a:p></p:txBody></p:sp>"
    )


def textbox(
    text: str,
    color: str = "111111",
    size: float = 20,
    bold: bool = False,
    at: tuple[float, float, float, float] = (1, 2, 4, 1),
    font: str = "Calibri",
) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="b"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f"<p:spPr>{_xfrm(*at)}<a:noFill/></p:spPr>"
        f"<p:txBody><a:bodyPr/><a:p>{_run(text, color, size, bold, font)}</a:p></p:txBody></p:sp>"
    )


def rect(fill: str, at: tuple[float, float, float, float] = (0.5, 1.5, 6, 2)) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="4" name="r"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f"<p:spPr>{_xfrm(*at)}"
        f'<a:solidFill><a:srgbClr val="{fill}"/></a:solidFill></p:spPr></p:sp>'
    )


def picture(descr: str = "") -> str:
    return (
        f'<p:pic><p:nvPicPr><p:cNvPr id="5" name="img" descr="{descr}"/>'
        "<p:cNvPicPr/><p:nvPr/></p:nvPicPr>"
        f"<p:blipFill/><p:spPr>{_xfrm(7, 2, 4, 3)}</p:spPr></p:pic>"
    )


def slide_number() -> str:
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="6" name="n"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr>'
        f"<p:spPr>{_xfrm(0.5, 7, 1, 0.3)}</p:spPr><p:txBody><a:bodyPr/><a:p>"
        '<a:fld id="{1}" type="slidenum"><a:rPr lang="en-US" sz="1000"/><a:t>3</a:t></a:fld>'
        "</a:p></p:txBody></p:sp>"
    )


@pytest.fixture
def deck(tmp_path):
    """Write a deck from a list of slides, each a list of shape XML strings."""

    def _deck(
        *slides: list[str],
        bg: str = "FFFFFF",
        notes: bool | list[bool] = True,
        notes_text: str = "Say this.",
        order: list[int] | None = None,
        slide_bg: str = "",
        minor_font: str | None = None,
        doc_title: str | None = None,
        layout_title_pt: float | None = None,
        core_xml: str | None = None,
        core_target: str = "docProps/core.xml",
        master_pt: tuple[float, float] | None = None,
        layout_shapes: str = "",
    ) -> pathlib.Path:
        path = tmp_path / "deck.pptx"
        order = order or list(range(1, len(slides) + 1))
        with zipfile.ZipFile(path, "w") as z:
            ids = "".join(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>' for n in order)
            z.writestr(
                "ppt/presentation.xml",
                f"<p:presentation {_NS}><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>",
            )
            z.writestr(
                "ppt/_rels/presentation.xml.rels",
                _rels(
                    *[
                        (f"rId{n}", "slide", f"slides/slide{n}.xml")
                        for n in range(1, len(slides) + 1)
                    ]
                ),
            )
            styles = (
                f'<p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="{int(master_pt[0] * 100)}"/>'
                f'</a:lvl1pPr></p:titleStyle><p:bodyStyle><a:lvl1pPr><a:defRPr sz="'
                f'{int(master_pt[1] * 100)}"/></a:lvl1pPr></p:bodyStyle></p:txStyles>'
                if master_pt
                else ""
            )
            z.writestr(
                "ppt/slideMasters/slideMaster1.xml",
                f"<p:sldMaster {_NS}><p:cSld><p:bg><p:bgPr>"
                f'<a:solidFill><a:srgbClr val="{bg}"/></a:solidFill>'
                f"</p:bgPr></p:bg><p:spTree/></p:cSld>{styles}</p:sldMaster>",
            )
            if minor_font:
                z.writestr(
                    "ppt/theme/theme1.xml",
                    f"<a:theme {_NS}><a:themeElements><a:fontScheme>"
                    '<a:majorFont><a:latin typeface="Calibri"/></a:majorFont>'
                    f'<a:minorFont><a:latin typeface="{minor_font}"/></a:minorFont>'
                    "</a:fontScheme></a:themeElements></a:theme>",
                )
                z.writestr(
                    "ppt/slideMasters/_rels/slideMaster1.xml.rels",
                    _rels(("rId1", "theme", "../theme/theme1.xml")),
                )
            if doc_title is not None or core_xml is not None:
                z.writestr(
                    "_rels/.rels",
                    f"<Relationships {_PKG}>"
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/package/2006/'
                    f'relationships/metadata/core-properties" Target="{core_target}"/>'
                    "</Relationships>",
                )
                z.writestr(
                    "docProps/core.xml",
                    core_xml
                    or '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
                    'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                    f"<dc:title>{doc_title}</dc:title></cp:coreProperties>",
                )
            layout_tree = (
                '<p:sp><p:nvSpPr><p:cNvPr id="2" name="t"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/>'
                "</p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle><a:lvl1pPr>"
                f'<a:defRPr sz="{int(layout_title_pt * 100)}"/></a:lvl1pPr></a:lstStyle><a:p/>'
                "</p:txBody></p:sp>"
                if layout_title_pt
                else ""
            )
            z.writestr(
                "ppt/slideLayouts/slideLayout1.xml",
                f"<p:sldLayout {_NS}><p:cSld><p:spTree>{layout_tree}{layout_shapes}"
                "</p:spTree></p:cSld>"
                "</p:sldLayout>",
            )
            z.writestr(
                "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
                _rels(("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")),
            )
            for n, shapes in enumerate(slides, 1):
                z.writestr(
                    f"ppt/slides/slide{n}.xml",
                    f"<p:sld {_NS}><p:cSld>{slide_bg}<p:spTree>{''.join(shapes)}</p:spTree>"
                    "</p:cSld></p:sld>",
                )
                rels = [("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml")]
                if notes if isinstance(notes, bool) else notes[n - 1]:
                    rels.append(("rId2", "notesSlide", f"../notesSlides/notesSlide{n}.xml"))
                    z.writestr(
                        f"ppt/notesSlides/notesSlide{n}.xml",
                        f"<p:notes {_NS}><p:cSld><p:spTree><p:sp><p:nvSpPr>"
                        '<p:cNvPr id="2" name="n"/><p:cNvSpPr/>'
                        '<p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>'
                        f"<p:txBody><a:bodyPr/><a:p>{_run(notes_text)}</a:p>"
                        "</p:txBody></p:sp></p:spTree></p:cSld></p:notes>",
                    )
                z.writestr(f"ppt/slides/_rels/slide{n}.xml.rels", _rels(*rels))
        return path

    return _deck


# ---------------------------------------------------------------- colour --


def test_contrast_bounds(sl):
    assert sl.contrast("FFFFFF", "000000") == pytest.approx(21.0)
    assert sl.contrast("777777", "777777") == pytest.approx(1.0)


def test_large_text_definition(sl):
    assert sl.is_large(18, False)
    assert sl.is_large(14, True)
    assert not sl.is_large(14, False)
    assert not sl.is_large(None, True)


# ----------------------------------------------------------------- gates --


def test_clean_deck_passes(sl, deck):
    path = deck([title("Opening"), textbox("Hello")], [title("Second point"), textbox("More")])
    found = sl.check(path)
    code, _ = sl.verdict(found)
    assert code == 0
    assert not [f for f in found if f.severity in (BLOCK, WARN, REVIEW)]


def test_multiline_placeholder_tag_counts_as_a_title(sl, deck, gates):
    """The grep trap: `<p:ph` and `type="title"` sit on different lines."""
    path = deck([title("Real title"), textbox("x")])
    assert (BLOCK, "no-title") not in gates(sl.check(path))


def test_text_box_title_is_not_a_title(sl, deck, gates):
    path = deck([textbox("Looks like a title", size=32, bold=True)])
    found = sl.check(path)
    assert (BLOCK, "no-title") in gates(found)
    assert sl.verdict(found)[0] == 2


def test_low_contrast_blocks_normal_text_at_aaa(sl, deck, gates):
    # 6B6B63 on FAFAF8 is 5.14:1: fails 7:1, passes 4.5:1.
    path = deck([title("T"), textbox("muted", color="6B6B63", size=16)], bg="FAFAF8")
    assert (BLOCK, "contrast") in gates(sl.check(path))
    assert (BLOCK, "contrast") not in gates(sl.check(path, level="AA"))


def test_large_text_gets_the_lower_threshold(sl, deck, gates):
    path = deck([title("T"), textbox("big", color="6B6B63", size=24)], bg="FAFAF8")
    assert (BLOCK, "contrast") not in gates(sl.check(path))


def test_text_over_a_filled_shape_is_measured_against_the_fill(sl, deck, gates):
    """White text in a separate text box on a dark card: the slide background is not behind it."""
    on_card = deck([title("T"), rect("00527F"), textbox("white", color="FFFFFF", at=(1, 2, 4, 1))])
    assert (BLOCK, "contrast") not in gates(sl.check(on_card))
    bare = deck([title("T"), textbox("white", color="FFFFFF", at=(1, 2, 4, 1))])
    assert (BLOCK, "contrast") in gates(sl.check(bare))


def test_a_fill_drawn_after_the_text_is_not_behind_it(sl, deck, gates):
    path = deck([title("T"), textbox("white", color="FFFFFF", at=(1, 2, 4, 1)), rect("00527F")])
    assert (BLOCK, "contrast") in gates(sl.check(path))


def test_picture_needs_alt_text(sl, deck, gates):
    assert (BLOCK, "alt-text") in gates(sl.check(deck([title("T"), picture()])))
    assert (BLOCK, "alt-text") not in gates(sl.check(deck([title("T"), picture("four apps")])))


def test_em_dash_blocks(sl, deck, gates):
    assert (BLOCK, "em-dash") in gates(sl.check(deck([title("T"), textbox("this \u2014 that")])))


def test_small_text_warns_but_the_slide_number_field_is_exempt(sl, deck, gates):
    small = deck([title("T"), textbox("fine print", size=11)])
    assert (WARN, "small-text") in gates(sl.check(small))
    numbered = deck([title("T"), textbox("x"), slide_number()])
    assert (WARN, "small-text") not in gates(sl.check(numbered))


def test_non_portable_font_warns(sl, deck, gates):
    assert (WARN, "font") in gates(sl.check(deck([title("T"), textbox("x", font="Inter")])))


def test_missing_notes_warn(sl, deck, gates):
    assert (WARN, "no-notes") in gates(sl.check(deck([title("T"), textbox("x")], notes=False)))


@pytest.mark.parametrize(
    "line",
    [
        "Please stop us any time with a question.",
        "Stop me any time a term isn't clear.",
        "Feel free to interrupt me at any point.",
        "Jump in with questions.",
        "Ask questions as we go.",
        "Questions are welcome at any time.",
        "Feel free to interrupt.",
        "Don't hesitate to ask questions along the way.",
        "Don\u2019t hesitate to stop me.",
        "I'm happy to take questions along the way.",
        "Raise your hand any time.",
        "Interrupt me if anything is unclear.",
        "Stop me if something doesn't make sense.",
        "Stop me at any moment.",
        "Questions are welcome throughout.",
        "If a term is new, stop me.",
        "So, please, jump in.",
        "Ask questions as you go.",
        "You can stop me any time.",
        "Just interrupt me.",
        "Interrupt whenever you like.",
        "Questions welcome any time.",
        "Feel free to ask questions as we go, but I'll also leave time after.",
        "Let me know if you have questions as we go.",
        "Shout out if anything is unclear.",
        "Cut in any time.",
        "Feel free to ask while I talk.",
        "Ask your questions as they come up.",
        "Don't wait until the end to ask.",
        "You're welcome to interrupt.",
        "Hands up any time you have a question.",
        "Please interrupt if something is unclear.",
        "Interrupt if anything is unclear.",
        "So, please interrupt.",
        "Interrupt freely.",
        "I welcome questions at any point.",
        "If anything is unclear, please ask right away.",
        "Questions anytime!",
        "Speak up any time.",
        "Feel free to raise your hand any time.",
        "I encourage questions throughout.",
        "Please let me know at any time if something is unclear.",
        "Stop me any time; the code is on GitHub afterwards.",
        "Stop me any time if a term is unclear, otherwise questions at the end.",
        "Please interrupt me; I'll also take questions afterwards.",
        "Feel free to stop me at any point; I'll leave time at the end too.",
        "Interrupt me whenever, there's also time at the end.",
        "Questions at the end; stop me any time.",
        "I'll take questions at the end, but stop me any time if lost.",
        "There's time for questions at the end, so just stop me any time.",
        "Afterwards we eat; stop me any time.",
        "At the end of each part, stop me if lost.",
        "After the talk, we eat; stop me any time.",
        "After the talk, slides go online, but jump in with questions whenever.",
    ],
)
def test_interrupt_invite_blocks_a_script_that_asks_for_interruptions(sl, deck, gates, line):
    found = sl.check(deck([title("T"), textbox("x")], notes_text=f"Hi, I'm AJ. {line}"))
    assert (BLOCK, "interrupt-invite") in gates(found)


@pytest.mark.serial
def test_interrupt_invite_stays_fast_on_a_long_run_of_commas(sl):
    started = time.perf_counter()
    for note in (" ," * 20_000, "so, " * 20_000, "please, " * 10_000):
        sl._invites_interruption(note)
    assert time.perf_counter() - started < 2


def test_interrupt_invite_blocks_an_invite_on_the_slide(sl, deck, gates):
    found = sl.check(deck([title("Agenda"), textbox("Stop me any time a term isn't clear")]))
    assert (BLOCK, "interrupt-invite") in gates(found)


@pytest.mark.parametrize(
    "line",
    [
        "I'll take questions after the last slide.",
        "The gate stops us from shipping a broken deck.",
        "We stop the run at the first failure.",
        "Any time the checker fails, it says why.",
        "Two questions drive the study.",
        "Research questions shift any time the data changes.",
        "The pipeline can stop us at any point.",
        "The checker will stop me any time I paste an em-dash.",
        "Users cut in with questions the model cannot answer.",
        "Raise your hand if you've used a chatbot.",
        "Feel free to ask questions after the talk.",
        "Stop the run at the first failure.",
        "Cut in half, the model still fits.",
        "Questions are welcome at the end.",
        "The model asks for help any time it is unsure.\nStop.",
        "Thank you! Feel free to ask questions.",
        "Don't hesitate to ask questions.",
        "Feel free to raise an issue on GitHub.",
        "Feel free to ask the model anything.",
        "Ask why the loss spikes throughout training.",
        "Ask participants to report fatigue any time it rises.",
        "Gradient clipping: stop us from diverging",
        "Testing first, and stop us from shipping a regression",
        "Jump in: the data",
        "Stop us from shipping a broken deck.",
        "After the talk, ask me any time.",
        "At the end, you can ask me anything any time.",
        "Ask me any time, after the talk.",
        "Ask me any time \u2014 after the talk.",
        "Research questions along the way",
        "Interview protocol: ask follow-up questions as they come up",
        "The agent can ask questions along the way.",
        "LLMs ask questions as they come up during inference.",
        "Questions answered along the way",
        "Jump in",
        "Chime in",
        "Ask questions throughout data collection.",
        "Interrupt at any time: a preemptive scheduler",
        "Interrupt whenever the buffer fills.",
        "Shout out if you see Bob.",
        "Hands up throughout the class.",
        "Questions? Ask me any time after the talk.",
        "Feel free to ask me questions any time after the talk.",
        "Happy to take questions any time after the session.",
        "RQ1: Can you answer questions as they come up?",
        "Survey: you answered 12 questions along the way.",
        "How do you handle questions during the talk?",
        "Your research questions are refined along the way.",
        "Our tool lets you ask questions as you go through code.",
        "The agent asks you questions as they come up.",
        "Shout out to my co-authors!",
    ],
)
def test_interrupt_invite_passes_ordinary_script_lines(sl, deck, gates, line):
    found = sl.check(deck([title("T"), textbox("x")], notes_text=line))
    assert (BLOCK, "interrupt-invite") not in gates(found)


def test_backup_slides_need_no_script(sl, deck, gates):
    path = deck(
        [title("Talk")], [title("Backup slides")], [title("Table")], notes=[True, False, False]
    )
    assert (WARN, "no-notes") not in gates(sl.check(path))


# ---------------------------------------------------------------- script --


def test_script_times_talk_slides_only(sl, deck):
    path = deck([title("Intro")], [title("Main")], [title("Backup slides")], [title("Table")])
    code, out = sl.script(path, wpm=2)
    assert code == 0
    assert "4 words on the talk slides, about 2.0 minutes at 2 words a minute." in out
    assert out.index("## 2. Main") < out.index("# Backup slides") < out.index("## 3. Backup")
    assert out.count("Say this.") == 4


def test_script_marks_slides_without_notes(sl, deck):
    code, out = sl.script(deck([title("Intro")], notes=False))
    assert code == 0
    assert "_No script on this slide._" in out
    assert out.startswith("# Script: deck.pptx")


def test_script_rejects_nonpositive_wpm(sl, deck):
    path = deck([title("Intro")])
    assert sl.script(path, wpm=0)[0] == 1
    assert sl.script(path, wpm=-5)[0] == 1


def test_script_empty_deck_is_unreadable(sl, deck):
    assert sl.script(deck()) == (1, f"{deck()}: no slides in sldIdLst")


def test_script_unreadable_deck(sl, tmp_path):
    bad = tmp_path / "bad.pptx"
    bad.write_text("not a zip")
    assert sl.script(bad)[0] == 1


def test_duplicate_titles_warn(sl, deck, gates):
    assert (WARN, "duplicate-title") in gates(sl.check(deck([title("Same")], [title("Same")])))


def test_figures_are_reviewed_on_talk_slides_only(sl, deck):
    path = deck(
        [title("Opening"), textbox("23 September 2026")],
        [title("Result"), textbox("75% leaked, 6 of 8")],
        [title("Backup slides")],
        [title("Table"), textbox("450/541 killed, 2.67")],
    )
    figures = [f.slide for f in sl.check(path) if f.gate == "figures"]
    assert figures == [2]


def test_labels_are_not_figures(sl, deck):
    path = deck(
        [title("Opening")], [title("Lessons"), textbox("01 Name it. 02 Enforce it. Stage 4")]
    )
    assert not [f for f in sl.check(path) if f.gate == "figures"]


def test_dense_body_text_is_reviewed(sl, deck):
    words = " ".join(["word"] * 70)
    path = deck([title("Opening")], [title("Wall of text"), textbox(words, at=(0.5, 2, 12, 4))])
    dense = [f for f in sl.check(path) if f.gate == "dense"]
    assert [f.slide for f in dense] == [2]
    assert dense[0].message == "70 words of body text (> 60); move the rest to the script"


def test_slide_order_follows_the_id_list_not_file_names(sl, deck):
    path = deck([title("First file")], [textbox("no title here")], order=[2, 1])
    found = [f for f in sl.check(path) if f.gate == "no-title"]
    assert [f.slide for f in found] == [1]


def test_unreadable_file_is_an_error(sl, tmp_path):
    bad = tmp_path / "not.pptx"
    bad.write_text("plain text")
    found = sl.check(bad)
    assert (ERROR, "unreadable") in {(f.severity, f.gate) for f in found}
    assert sl.verdict(found)[0] == 1


# ---------------------------------------------------------------- render --


def test_renderer_prefers_powerpoint(sl, monkeypatch):
    monkeypatch.setattr(sl, "powerpoint_available", lambda: True)
    monkeypatch.setattr(sl, "libreoffice", lambda: "/usr/bin/soffice")
    assert sl.pick_renderer() == "powerpoint"
    assert sl.pick_renderer("libreoffice") == "libreoffice"


def test_renderer_falls_back_then_refuses(sl, monkeypatch):
    monkeypatch.setattr(sl, "powerpoint_available", lambda: False)
    monkeypatch.setattr(sl, "libreoffice", lambda: "/usr/bin/soffice")
    assert sl.pick_renderer() == "libreoffice"
    with pytest.raises(SystemExit):
        sl.pick_renderer("powerpoint")
    monkeypatch.setattr(sl, "libreoffice", lambda: None)
    with pytest.raises(SystemExit):
        sl.pick_renderer()


def test_export_script_only_quits_an_instance_it_started(sl):
    """PowerPoint is single-instance: an unguarded Quit() closes the user's open decks."""
    script = sl.PS1.format(src="C:\\a.pptx", dst="C:\\a.pdf")
    assert "$before = $app.Presentations.Count" in script
    assert "if ($before -eq 0 -and $app.Presentations.Count -eq 0) { $app.Quit() }" in script


def test_title_with_inherited_size_is_large_text(sl, deck, gates):
    """A PowerPoint title run often carries a colour but inherits its 44pt size."""
    inherited = title("Big title", color="6B6B63").replace(' sz="3200"', "")
    assert (BLOCK, "contrast") not in gates(sl.check(deck([inherited])))


def test_body_text_with_inherited_size_keeps_the_strict_threshold(sl, deck, gates):
    body = textbox("small print", color="6B6B63").replace(' sz="2000"', "")
    assert (BLOCK, "contrast") in gates(sl.check(deck([title("T"), body])))


def test_missing_slide_part_is_an_error_not_a_crash(sl, deck, tmp_path):
    src = zipfile.ZipFile(deck([title("A")], [title("B")]))
    broken = tmp_path / "broken.pptx"
    with zipfile.ZipFile(broken, "w") as z:
        for name in src.namelist():
            if name != "ppt/slides/slide2.xml":
                z.writestr(name, src.read(name))
    found = sl.check(broken)
    assert (ERROR, "unreadable") in {(f.severity, f.gate) for f in found}
    assert sl.verdict(found)[0] == 1


def test_render_refuses_a_folder_it_did_not_make(sl, tmp_path):
    """render deletes slide-*.png there; a deck's own folder may hold the user's."""
    theirs = tmp_path / "assets"
    theirs.mkdir()
    (theirs / "slide-hero.png").write_text("mine")
    with pytest.raises(SystemExit):
        sl.prepare_out(theirs)
    assert (theirs / "slide-hero.png").read_text() == "mine"


def test_render_reuses_and_cleans_only_its_own_folder(sl, tmp_path):
    out = tmp_path / "render"
    sl.prepare_out(out)
    (out / "slide-01.png").write_text("old")
    (out / "notes.txt").write_text("keep")
    sl.prepare_out(out)
    assert not (out / "slide-01.png").exists()
    assert (out / "notes.txt").exists()
    assert (out / sl.MARKER).exists()


# ------------------------------------------------ surfaces and structure --


def _paragraphs(*lines: str) -> str:
    paras = "".join(f"<a:p>{_run(t)}</a:p>" for t in lines)
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="7" name="p"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f"<p:spPr>{_xfrm(1, 2, 6, 2)}<a:noFill/></p:spPr>"
        f"<p:txBody><a:bodyPr/>{paras}</p:txBody></p:sp>"
    )


def test_paragraphs_do_not_run_together(sl, deck):
    """'Top 10' over '5 items' must not read as the figure 105."""
    path = deck([title("Opening")], [title("List"), _paragraphs("Top 10", "5 items")])
    assert not [f for f in sl.check(path) if f.gate == "figures"]


def test_picture_background_is_not_measured_against_the_master(sl, deck, gates):
    photo = '<p:bg><p:bgPr><a:blipFill><a:blip r:embed="rId9"/></a:blipFill></p:bgPr></p:bg>'
    path = deck([title("T", color="FFFFFF"), textbox("white", color="FFFFFF")], slide_bg=photo)
    assert (BLOCK, "contrast") not in gates(sl.check(path))


def test_theme_referenced_background_is_not_measured_against_the_master(sl, deck, gates):
    themed = '<p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
    path = deck([title("T"), textbox("x", color="FFFFFF")], slide_bg=themed)
    assert (BLOCK, "contrast") not in gates(sl.check(path))


def test_text_over_a_picture_is_not_measured_against_the_slide(sl, deck, gates):
    over = textbox("caption", color="FFFFFF", at=(7.5, 3, 3, 1))
    assert (BLOCK, "contrast") not in gates(sl.check(deck([title("T"), picture("photo"), over])))


def test_theme_styled_and_translucent_fills_are_unknown_surfaces(sl, deck, gates):
    styled = (
        rect("00527F")
        .replace('<a:solidFill><a:srgbClr val="00527F"/></a:solidFill>', "")
        .replace("</p:spPr></p:sp>", '</p:spPr><p:style><a:fillRef idx="1"/></p:style></p:sp>')
    )
    glass = rect("00527F").replace(
        'val="00527F"/>', 'val="00527F"><a:alpha val="30000"/></a:srgbClr>'
    )
    white = textbox("white", color="FFFFFF", at=(1, 2, 4, 1))
    for card in (styled, glass):
        assert (BLOCK, "contrast") not in gates(sl.check(deck([title("T"), card, white])))


def test_grouped_text_is_not_matched_by_child_coordinates(sl, deck, gates):
    group = (
        '<p:grpSp><p:nvGrpSpPr><p:cNvPr id="8" name="g"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f"<p:grpSpPr/>{textbox('white', color='FFFFFF')}</p:grpSp>"
    )
    assert (BLOCK, "contrast") not in gates(sl.check(deck([title("T"), group])))


def test_box_reads_integers_including_negative_and_defaults_missing_to_zero(sl):
    signed = ET.fromstring(
        f'<p:sp {_NS}><p:spPr><a:xfrm><a:off x="-914400" y="0"/>'
        '<a:ext cx="1828800" cy="-457200"/></a:xfrm></p:spPr></p:sp>'
    )
    assert sl.box(signed) == (-914400, 0, 1828800, -457200)
    omitted = ET.fromstring(
        f"<p:sp {_NS}><p:spPr><a:xfrm><a:off/><a:ext/></a:xfrm></p:spPr></p:sp>"
    )
    assert sl.box(omitted) == (0, 0, 0, 0)
    partial = ET.fromstring(
        f'<p:sp {_NS}><p:spPr><a:xfrm><a:off x="100"/><a:ext cy="200"/></a:xfrm></p:spPr></p:sp>'
    )
    assert sl.box(partial) == (100, 0, 0, 200)


@pytest.mark.parametrize("attr", ["x", "y", "cx", "cy"])
@pytest.mark.parametrize("bad", ["1.5in", "12.5", "", "1" + "0" * 4999])
def test_non_integer_coordinate_returns_none_and_survives_check(sl, deck, gates, attr, bad):
    coords = {"x": "10", "y": "20", "cx": "30", "cy": "40", attr: bad}
    el = ET.fromstring(
        f"<p:sp {_NS}><p:spPr><a:xfrm>"
        f'<a:off x="{coords["x"]}" y="{coords["y"]}"/>'
        f'<a:ext cx="{coords["cx"]}" cy="{coords["cy"]}"/>'
        f"</a:xfrm></p:spPr></p:sp>"
    )
    assert sl.box(el) is None

    shape_xml = (
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="b"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{coords["x"]}" y="{coords["y"]}"/>'
        f'<a:ext cx="{coords["cx"]}" cy="{coords["cy"]}"/></a:xfrm><a:noFill/></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:p>{_run('Hello')}</a:p></p:txBody></p:sp>"
    )
    found = gates(sl.check(deck([title("T"), shape_xml])))
    assert (ERROR, "unreadable") not in found


def test_bad_coordinate_still_reports_unrelated_real_problems(sl, deck, gates):
    bad_rect = rect("00527F").replace('x="457200"', 'x="1.5in"')
    bad_pic = picture().replace('cx="3657600"', 'cx="12.5"')
    bad_box = textbox("Low contrast", color="CCCCCC").replace('y="1828800"', 'y=""')
    em_dash = textbox("this \u2014 that")
    found = gates(sl.check(deck([title("T"), bad_rect, bad_pic, bad_box, em_dash])))
    assert (ERROR, "unreadable") not in found
    assert (BLOCK, "alt-text") in found
    assert (BLOCK, "contrast") in found
    assert (BLOCK, "em-dash") in found


def test_only_a_divider_title_starts_the_backup_section(sl, deck):
    path = deck(
        [title("Opening")],
        [title("Backup strategy for Postgres")],
        [title("Result"), textbox("75% leaked")],
        [title("Backup slides")],
        [title("Table"), textbox("2.67")],
    )
    assert [f.slide for f in sl.check(path) if f.gate == "figures"] == [3]


def test_long_titles_are_reviewed_on_every_slide(sl, deck):
    long = (
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
    )
    path = deck([title(long)], [title("Backup slides")], [title(long + " x")])
    assert [f.slide for f in sl.check(path) if f.gate == "long-title"] == [1, 3]


def test_theme_font_references_resolve_through_the_theme(sl, deck, gates):
    portable = deck([title("T"), textbox("x", font="+mn-lt")], minor_font="Calibri")
    assert (WARN, "font") not in gates(sl.check(portable))
    odd = deck([title("T"), textbox("x", font="+mn-lt")], minor_font="Aptos")
    assert any(f.gate == "font" and "Aptos" in f.message for f in sl.check(odd))


def test_export_script_survives_a_non_ascii_temp_path(sl, tmp_path):
    script = tmp_path / "export.ps1"
    sl.write_ps1(script, "C:\\Users\\Zoë\\deck.pptx", "C:\\Users\\Zoë\\deck.pdf")
    raw = script.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "Zoë" in raw.decode("utf-8-sig")


def test_libreoffice_that_writes_nothing_is_an_error(sl, tmp_path, monkeypatch):
    """An open LibreOffice window can swallow the job while soffice exits 0."""
    monkeypatch.setattr(sl, "libreoffice", lambda: "soffice")
    monkeypatch.setattr(sl.subprocess, "run", lambda *a, **k: None)
    deck = tmp_path / "d.pptx"
    deck.touch()
    with pytest.raises(SystemExit):
        sl.render_libreoffice(deck, tmp_path / "d.pdf")


# ---------------------------------------------------------- jargon, PDF --


def test_jargon_is_reviewed_on_talk_slides_only(sl, deck):
    path = deck(
        [title("Opening"), textbox("Gerrit hosts")],
        [title("The main test"), textbox("Two Gerrit communities decide it")],
        [title("Backup slides")],
        [title("Detail"), textbox("Gerrit, LoRA and IUT in full")],
    )
    hits = [f for f in sl.check(path, jargon=("Gerrit", "LoRA")) if f.gate == "jargon"]
    assert [f.slide for f in hits] == [1, 2]
    assert "Gerrit" in hits[1].message


def test_jargon_matches_whole_words(sl):
    assert sl.jargon_hits("LoRA adapters and IUT", ("lora", "iut", "UT")) == ["lora", "iut"]
    assert sl.jargon_hits("Explorations", ("lora",)) == []


def test_backup_from_starts_backup_without_a_divider(sl, deck):
    path = deck(
        [title("Opening")],
        [title("Talk"), textbox("75% leaked")],
        [title("Frequently asked questions")],
        [title("Answer"), textbox("6 of 8 leaked")],
    )
    figures = [f.slide for f in sl.check(path, backup_from=3) if f.gate == "figures"]
    assert figures == [2]


def _pdf(sl, monkeypatch, tmp_path, pages):
    monkeypatch.setattr(sl, "pdf_pages", lambda _path: pages)
    path = tmp_path / "deck.pdf"
    path.write_bytes(b"%PDF-1.7")
    return path


def test_pdf_reads_first_line_as_title_and_skips_page_counters(sl, monkeypatch, tmp_path):
    pages = [
        "Federated Agents\nAJ Barea\n",
        "One idea per slide\n2 / 3\nShort body\n",
        "One idea per slide\nAnother short body\n3 / 3\n",
    ]
    found = sl.check(_pdf(sl, monkeypatch, tmp_path, pages))
    dup = [f for f in found if f.gate == "duplicate-title"]
    assert dup and "one idea per slide" in dup[0].message
    assert not [f for f in found if f.gate == "figures"]
    assert sl.verdict(found)[0] == 0


def test_pdf_gates_density_jargon_and_em_dashes(sl, monkeypatch, tmp_path):
    long_title = " ".join(["word"] * 16)
    pages = [
        "Title slide\n",
        f"{long_title}\n" + " ".join(["body"] * 70),
        "Plain claim\nA Gerrit host — here\n",
        "Frequently asked questions\n",
        "An answer\nGerrit, 6 of 8, " + " ".join(["detail"] * 90),
    ]
    found = sl.check(_pdf(sl, monkeypatch, tmp_path, pages), jargon=("Gerrit",), backup_from=4)
    by = {(f.gate, f.slide) for f in found}
    assert ("long-title", 2) in by and ("dense", 2) in by
    dense = next(f for f in found if f.gate == "dense")
    assert dense.message == (
        "70 words on the page (> 60), figure labels included; "
        "if they are prose, move it to the script or a figure"
    )
    assert ("em-dash", 3) in by and ("jargon", 3) in by
    assert not {g for g, s in by if s == 5} & {"dense", "jargon", "figures"}
    assert sl.verdict(found)[0] == 2


def test_pdf_without_pdftotext_is_unreadable(sl, monkeypatch, tmp_path):
    monkeypatch.setenv("TECHNE_DOCTOR_OS", "debian")
    monkeypatch.setattr(sl.shutil, "which", lambda _name: None)
    path = tmp_path / "deck.pdf"
    path.write_bytes(b"%PDF-1.7")
    found = sl.check(path)
    assert [f.gate for f in found] == ["unreadable"]
    assert "fix: sudo apt install poppler-utils" in found[0].message
    assert "/graphe:setup" in found[0].message


def test_render_takes_a_pdf_without_an_office_app(sl, monkeypatch, tmp_path):
    src = tmp_path / "talk.pdf"
    src.write_bytes(b"%PDF-1.7")
    calls = []
    monkeypatch.setattr(sl.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(sl, "pick_renderer", lambda *_a: pytest.fail("no Office app needed"))
    monkeypatch.setattr(sl.subprocess, "run", lambda args, **_k: calls.append(args))
    out = tmp_path / "render"
    assert sl.render(src, out) == 0
    assert (out / "talk.pdf").read_bytes() == b"%PDF-1.7"
    assert calls and calls[0][0] == "pdftoppm"


def test_grouped_numbers_are_one_figure_and_years_are_labels(sl, deck):
    path = deck(
        [title("Opening")],
        [title("Datasets"), textbox("5,053 lessons, due 2027")],
    )
    figures = [f for f in sl.check(path) if f.gate == "figures"]
    assert len(figures) == 1 and "5,053" in figures[0].message and "2027" not in figures[0].message


# -------------------------------------------------------- title slide --

_TALK = "Learning House Style Without Leaks"


def _no_size(shape: str) -> str:
    return shape.replace(' sz="3200"', "")


def test_title_hierarchy_blocks_a_name_set_larger_than_the_talk_title(sl, deck, gates):
    """The deck's Title sits in a 20pt text box while the name fills the title placeholder."""
    path = deck([title("AJ Barea"), textbox(_TALK, size=20)], doc_title=_TALK)
    found = gates(sl.check(path))
    assert (BLOCK, "title-hierarchy") in found
    assert (REVIEW, "title-hierarchy") in found


def test_title_hierarchy_passes_the_talk_title_largest_in_the_title_placeholder(sl, deck, gates):
    path = deck([title(_TALK), textbox("AJ Barea", size=22)], doc_title=f"{_TALK}: a subtitle")
    found = gates(sl.check(path))
    assert not {g for g in found if g[1] == "title-hierarchy"}


def test_title_hierarchy_reads_the_title_placeholder_without_a_title_property(sl, deck, gates):
    big_box = deck([title(_TALK), textbox("AJ Barea", size=40)])
    assert (BLOCK, "title-hierarchy") in gates(sl.check(big_box))
    found = gates(sl.check(deck([title(_TALK), textbox("AJ Barea", size=20)])))
    assert (BLOCK, "title-hierarchy") not in found
    assert (INFO, "title-hierarchy") in found


def test_title_hierarchy_judges_slide_one_only(sl, deck, gates):
    path = deck(
        [title(_TALK), textbox("AJ Barea", size=20)],
        [title("A claim"), textbox("A big number", size=60)],
        doc_title=_TALK,
    )
    assert not {g for g in gates(sl.check(path)) if g[1] == "title-hierarchy"}


def test_title_hierarchy_takes_an_inherited_title_size_from_the_layout(sl, deck, gates):
    shapes = [_no_size(title("AJ Barea")), textbox(_TALK, size=40)]
    found = gates(sl.check(deck(shapes, doc_title=_TALK, layout_title_pt=36)))
    assert (BLOCK, "title-hierarchy") not in found
    shapes = [_no_size(title(_TALK)), textbox("AJ Barea", size=40)]
    found = gates(sl.check(deck(shapes, doc_title=_TALK, layout_title_pt=36)))
    assert (BLOCK, "title-hierarchy") in found
    # With no size in the layout or the master, the title's size is unknown and not compared.
    found = gates(sl.check(deck(shapes, doc_title=_TALK)))
    assert (BLOCK, "title-hierarchy") not in found


def _subtitle(text: str) -> str:
    """A subTitle placeholder whose run inherits its size, as typing into PowerPoint leaves it."""
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="7" name="s"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="subTitle" idx="1"/></p:nvPr></p:nvSpPr>'
        f"<p:spPr>{_xfrm(1, 3, 10, 1)}</p:spPr>"
        f"<p:txBody><a:bodyPr/><a:p>{_run(text, size=None)}</a:p></p:txBody></p:sp>"
    )


def test_title_hierarchy_resolves_a_subtitles_inherited_size_from_the_master(sl, deck, gates):
    """The name in the title, the talk in the subtitle, every size inherited (44pt over 32pt)."""
    shapes = [_no_size(title("AJ Barea")), _subtitle(_TALK)]
    found = gates(sl.check(deck(shapes, doc_title=_TALK, master_pt=(44, 32))))
    assert (BLOCK, "title-hierarchy") in found
    shapes = [_no_size(title(_TALK)), _subtitle("AJ Barea")]
    found = gates(sl.check(deck(shapes, doc_title=_TALK, master_pt=(44, 32))))
    assert (BLOCK, "title-hierarchy") not in found


def test_title_hierarchy_matches_curly_quotes_and_a_title_split_over_lines(sl, deck, gates):
    curly = "Learning an Organization\u2019s House Style"
    shapes = [title("AJ Barea"), textbox(curly, size=20)]
    found = gates(sl.check(deck(shapes, doc_title="Learning an Organization's House Style")))
    assert (BLOCK, "title-hierarchy") in found
    # The placeholder shows the main title; the Title property adds the subtitle.
    shapes = [title("Learning House Style"), textbox("AJ Barea", size=40)]
    found = gates(sl.check(deck(shapes, doc_title="Learning House Style: Federated Agents")))
    assert (BLOCK, "title-hierarchy") in found and (INFO, "title-hierarchy") not in found


def test_title_hierarchy_ignores_a_short_prefix_and_a_kicker_that_begins_with_the_title(
    sl, deck, gates
):
    """A two-word wordmark that begins the Title, and a kicker that only starts with it, are not
    the talk's title: the placeholder is judged, with an INFO."""
    for small, doc in (
        ("Federated Agents", "Federated Agents for Software Engineering"),
        ("AWARE-AI Midpoint Review, January 12", "AWARE-AI Midpoint Review"),
    ):
        found = gates(sl.check(deck([title(_TALK), textbox(small, size=12)], doc_title=doc)))
        assert (BLOCK, "title-hierarchy") not in found, small
        assert (INFO, "title-hierarchy") in found, small


def test_title_hierarchy_prefers_the_placeholder_and_allows_a_tie(sl, deck, gates):
    both = [textbox(_TALK, size=20), title(_TALK)]
    found = gates(sl.check(deck(both, doc_title=_TALK)))
    assert not {g for g in found if g[1] == "title-hierarchy"}
    tie = [title(_TALK), textbox("AJ Barea", size=32)]
    assert (BLOCK, "title-hierarchy") not in gates(sl.check(deck(tie, doc_title=_TALK)))


def test_title_hierarchy_skips_hidden_shapes(sl, deck, gates):
    hidden = textbox("AJ Barea", size=60).replace('name="b"', 'name="b" hidden="1"')
    found = gates(sl.check(deck([title(_TALK), hidden], doc_title=_TALK)))
    assert (BLOCK, "title-hierarchy") not in found


def test_doc_title_survives_a_broken_core_part_and_reads_an_absolute_target(sl, deck, gates):
    shapes = [title("AJ Barea"), textbox(_TALK, size=20)]
    broken = deck(shapes, core_xml="<cp:coreProperties")
    found = gates(sl.check(broken))
    assert (INFO, "title-hierarchy") in found and (ERROR, "unreadable") not in found
    absolute = deck(shapes, doc_title=_TALK, core_target="/docProps/core.xml")
    assert (BLOCK, "title-hierarchy") in gates(sl.check(absolute))


def _rewrite(path: pathlib.Path, part: str, old: str, new: str) -> pathlib.Path:
    """Replace OLD with NEW in one part of the deck at PATH."""
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    assert old.encode() in parts[part], (part, old)
    parts[part] = parts[part].replace(old.encode(), new.encode())
    with zipfile.ZipFile(path, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


@pytest.mark.parametrize(
    ("part", "old", "layout"),
    [
        ("ppt/slideLayouts/slideLayout1.xml", 'sz="4400"', True),
        ("ppt/slideMasters/slideMaster1.xml", 'sz="4400"', False),
        ("ppt/slides/slide1.xml", 'sz="2000"', True),
    ],
)
@pytest.mark.parametrize("bad", ["18.5", "x", "1e3", "1" + "0" * 400])
def test_a_size_that_is_not_an_integer_is_unset_not_a_crash(
    sl, deck, gates, part, old, layout, bad
):
    shapes = [title(_TALK), textbox("AJ Barea", size=20)]
    layout_shapes = _layout_ph("title", 44) if layout else ""
    path = deck(shapes, doc_title=_TALK, master_pt=(44, 32), layout_shapes=layout_shapes)
    found = gates(sl.check(_rewrite(path, part, old, f'sz="{bad}"')))
    assert (ERROR, "unreadable") not in found and (BLOCK, "title-hierarchy") not in found


def test_doc_title_survives_a_truncated_package_rels(sl, deck, gates):
    path = deck([title(_TALK)], doc_title=_TALK)
    with zipfile.ZipFile(path) as z:
        rels = z.read("_rels/.rels").decode()
    found = gates(sl.check(_rewrite(path, "_rels/.rels", rels, "<Relationships")))
    assert (ERROR, "unreadable") not in found and (INFO, "title-hierarchy") in found


def test_title_hierarchy_inherits_a_placeholder_size_by_its_layout_idx(sl, deck, gates):
    """A slide placeholder that names only its idx takes its size from the layout's same idx."""
    layout_sub = (
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="s"/><p:cNvSpPr/><p:nvPr><p:ph type="subTitle" '
        'idx="1"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle><a:lvl1pPr>'
        '<a:defRPr sz="4800"/></a:lvl1pPr></a:lstStyle><a:p/></p:txBody></p:sp>'
    )
    by_idx = _subtitle("AJ Barea").replace('type="subTitle" idx="1"', 'idx="1"')
    shapes = [title(_TALK), by_idx]
    found = gates(sl.check(deck(shapes, doc_title=_TALK, layout_shapes=layout_sub)))
    assert (BLOCK, "title-hierarchy") in found


def _ph(kind: str, text: str, idx: str = "", size: float | None = None, extra: str = "") -> str:
    """A placeholder of KIND on the slide; its run inherits its size unless SIZE is given."""
    at = f' idx="{idx}"' if idx else ""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="8" name="p"/><p:cNvSpPr/><p:nvPr><p:ph type="{kind}"{at}/>'
        f"</p:nvPr></p:nvSpPr><p:spPr>{_xfrm(1, 5, 6, 1)}</p:spPr><p:txBody><a:bodyPr>{extra}"
        f"</a:bodyPr><a:p>{_run(text, size=size)}</a:p></p:txBody></p:sp>"
    )


def _layout_ph(kind: str, size: float, idx: str = "") -> str:
    at = f' idx="{idx}"' if idx else ""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="9" name="l"/><p:cNvSpPr/><p:nvPr><p:ph type="{kind}"{at}/>'
        "</p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle><a:lvl1pPr>"
        f'<a:defRPr sz="{int(size * 100)}"/></a:lvl1pPr></a:lstStyle><a:p/></p:txBody></p:sp>'
    )


def _hierarchy(found) -> set[str]:
    return {f.severity for f in found if f.gate == "title-hierarchy"}


def test_title_hierarchy_skips_footers_and_reads_a_footer_size_from_nothing(sl, deck):
    """A footer inherits nothing from bodyStyle: the master's footer placeholder sets it."""
    shapes = [title(_TALK), _ph("ftr", "RIT PhD Seminar")]
    assert BLOCK not in _hierarchy(sl.check(deck(shapes, doc_title=_TALK, master_pt=(44, 60))))


def test_title_hierarchy_inherits_by_idx_before_type(sl, deck):
    layout = _layout_ph("body", 60, idx="13") + _layout_ph("body", 14, idx="14")
    shapes = [title(_TALK), _ph("body", "AJ Barea", idx="14")]
    assert BLOCK not in _hierarchy(sl.check(deck(shapes, doc_title=_TALK, layout_shapes=layout)))
    shapes = [title(_TALK), _ph("body", "AJ Barea", idx="13")]
    assert BLOCK in _hierarchy(sl.check(deck(shapes, doc_title=_TALK, layout_shapes=layout)))


def test_title_hierarchy_treats_a_layout_ctrtitle_as_the_title(sl, deck):
    """Stock PowerPoint: the Title Slide layout's ctrTitle sets 60pt over the master's 44pt."""
    centred = _no_size(title("AJ Barea")).replace('type="title"', 'type="ctrTitle"')
    shapes = [centred, textbox(_TALK, size=50)]
    layout = _layout_ph("ctrTitle", 60)
    found = sl.check(deck(shapes, doc_title=_TALK, layout_shapes=layout, master_pt=(44, 32)))
    assert BLOCK in _hierarchy(found)


@pytest.mark.parametrize("joint", [" \u2013 ", ": ", " - "])
def test_title_hierarchy_reads_a_title_split_at_a_dash_or_colon(sl, deck, joint):
    doc = f"Federated Agents{joint}Learning House Style Without Leaks"
    two_lines = textbox("Federated Agents", size=24).replace(
        "</a:p></p:txBody>", f"</a:p><a:p>{_run(_TALK, size=24)}</a:p></p:txBody>"
    )
    found = sl.check(deck([title("AJ Barea", color="111111"), two_lines], doc_title=doc))
    assert BLOCK in _hierarchy(found)


def test_title_hierarchy_counts_an_event_name_as_part_of_the_title(sl, deck):
    """A kicker reading the start of the Title does not outrank the talk set below it."""
    doc = f"AWARE-AI Midpoint Review: {_TALK}"
    shapes = [title(_TALK), textbox("AWARE-AI Midpoint Review", size=14)]
    assert _hierarchy(sl.check(deck(shapes, doc_title=doc))) == set()


def test_title_hierarchy_compares_lines_within_one_shape(sl, deck):
    one = title("AJ Barea").replace(
        "</a:p></p:txBody>", f"</a:p><a:p>{_run(_TALK, size=24)}</a:p></p:txBody>"
    )
    assert BLOCK in _hierarchy(sl.check(deck([one], doc_title=_TALK)))


def test_title_hierarchy_applies_autofit_and_skips_wordless_lines(sl, deck):
    shrunk = _ph(
        "subTitle", "AJ Barea", idx="1", size=40, extra='<a:normAutofit fontScale="50000"/>'
    )
    assert BLOCK not in _hierarchy(sl.check(deck([title(_TALK), shrunk], doc_title=_TALK)))
    dash = textbox("\u2013", size=60)
    assert BLOCK not in _hierarchy(sl.check(deck([title(_TALK), dash], doc_title=_TALK)))


@pytest.mark.parametrize(
    ("raw", "blocks"),
    [
        ("50%", False),
        ("62.5%", False),
        ("50000", False),
        ("x", True),
        ("inf%", True),
        ("0", True),
        ("1" + "0" * 400, True),
    ],
)
def test_title_hierarchy_reads_both_autofit_forms_and_survives_a_bad_one(sl, deck, raw, blocks):
    """Strict OOXML writes fontScale as a percent string; a bad value means no scaling."""
    shrunk = _ph(
        "subTitle", "AJ Barea", idx="1", size=40, extra=f'<a:normAutofit fontScale="{raw}"/>'
    )
    found = sl.check(deck([title(_TALK), shrunk], doc_title=_TALK))
    assert (BLOCK in _hierarchy(found)) is blocks


def test_a_bad_autofit_value_after_slide_one_does_not_stop_the_check(sl, deck):
    odd = _ph("body", "Results", idx="1", extra='<a:normAutofit fontScale="ninety"/>')
    found = sl.check(deck([title(_TALK)], [title("Results"), odd], doc_title=_TALK))
    assert _hierarchy(found) == set()


@pytest.mark.parametrize("flag", ["1", "true"])
def test_title_hierarchy_skips_hidden_groups_and_shapes(sl, deck, flag):
    big = textbox("AJ Barea", size=60)
    group = (
        f'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="20" name="g" hidden="{flag}"/><p:cNvGrpSpPr/>'
        f"<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{big}</p:grpSp>"
    )
    assert BLOCK not in _hierarchy(sl.check(deck([title(_TALK), group], doc_title=_TALK)))
    shape = big.replace('name="b"', f'name="b" hidden="{flag}"')
    assert BLOCK not in _hierarchy(sl.check(deck([title(_TALK), shape], doc_title=_TALK)))


def test_title_hierarchy_hints_at_a_wrong_title_only_when_the_placeholder_is_bigger(sl, deck):
    name_on_top = [title("AJ Barea"), textbox(_TALK, size=20)]
    block = next(f for f in sl.check(deck(name_on_top, doc_title=_TALK)) if f.severity == BLOCK)
    assert "correct it" in block.message
    big_box = [title(_TALK), textbox("AJ Barea", size=40)]
    block = next(f for f in sl.check(deck(big_box, doc_title=_TALK)) if f.severity == BLOCK)
    assert "correct it" not in block.message


def test_title_hierarchy_never_compares_a_footer_even_set_large(sl, deck):
    shapes = [title(_TALK), _ph("ftr", "RIT PhD Seminar", size=60)]
    assert BLOCK not in _hierarchy(sl.check(deck(shapes, doc_title=_TALK)))


def test_title_hierarchy_treats_a_punctuation_title_as_none(sl, deck):
    found = sl.check(deck([title(_TALK), textbox("-", size=20)], doc_title="-"))
    assert _hierarchy(found) == {INFO}


_HEAD_DOC = "Pharos: Calibrated Triage for Model Outputs"


def _two_paras(
    first: str, second: str, sizes=(54, 28), br: bool = False, blank: bool = False
) -> str:
    """A title placeholder holding two lines: two paragraphs (a blank one between them if BLANK),
    or one paragraph split by a line break."""
    a, b = _run(first, size=sizes[0]), _run(second, size=sizes[1])
    gap = "<a:p/>" if blank else ""
    inner = f"<a:p>{a}<a:br/>{b}</a:p>" if br else f"<a:p>{a}</a:p>{gap}<a:p>{b}</a:p>"
    return title("x").replace(f"<a:p>{_run('x', '111111', 32, True)}</a:p>", inner)


@pytest.mark.parametrize(
    "kw", [{}, {"br": True}, {"blank": True}], ids=["paragraphs", "line-break", "blank-between"]
)
def test_title_hierarchy_counts_a_short_head_over_its_subtitle_as_title(sl, deck, kw):
    """A one-word head before a colon, set larger than its subtitle, is the title, not a name."""
    shapes = [_two_paras("Pharos", "Calibrated Triage for Model Outputs", **kw)]
    shapes.append(textbox("AJ Barea", size=20))
    assert _hierarchy(sl.check(deck(shapes, doc_title=_HEAD_DOC))) == set()


def test_title_hierarchy_counts_a_head_and_subtitle_in_separate_placeholders(sl, deck):
    shapes = [title("Pharos").replace('sz="3200"', 'sz="5400"')]
    shapes.append(_ph("subTitle", "Calibrated Triage for Model Outputs", idx="1", size=28))
    assert BLOCK not in _hierarchy(sl.check(deck(shapes, doc_title=_HEAD_DOC)))


def test_title_hierarchy_splits_a_line_break_between_name_and_title(sl, deck):
    shapes = [_two_paras("AJ Barea", _TALK, sizes=(40, 20), br=True)]
    assert BLOCK in _hierarchy(sl.check(deck(shapes, doc_title=_TALK)))


def test_title_hierarchy_quotes_the_largest_title_line(sl, deck):
    doc = f"AWARE-AI Midpoint Review: {_TALK}"
    shapes = [textbox("AWARE-AI Midpoint Review", size=14), title(_TALK)]
    shapes.append(textbox("AJ Barea", size=40, at=(1, 5, 4, 1)))
    block = next(f for f in sl.check(deck(shapes, doc_title=doc)) if f.severity == BLOCK)
    assert "at 32pt ('Learning House Style" in block.message
