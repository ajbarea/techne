"""What a reader of a draft sees, and whether that is the approved text."""

import base64
import random
import re
import time

import pytest
from epistole import mime, server, visible

LETTER = (
    "Good morning Dr. Rivera,\n\nI can't make Friday; Monday works.\n\n"
    "The notes are at https://x.example/notes.\n\nBest,\nSam"
)


def raw(plain, html, *, plain_head="Content-Type: text/plain; charset=utf-8", html_head=None):
    html_head = html_head or "Content-Type: text/html; charset=utf-8"
    return (
        "To: b@example.com\r\nSubject: Plan\r\n"
        'Content-Type: multipart/alternative; boundary="alt"\r\n\r\n'
        f"--alt\r\n{plain_head}\r\n\r\n{plain}\r\n--alt\r\n{html_head}\r\n\r\n{html}\r\n--alt--\r\n"
    )


def read(source):
    data = source.encode() if isinstance(source, str) else source
    return visible.read(server._read_raw(base64.urlsafe_b64encode(data).decode()))


def seen(html):
    return read(raw("x", html)).shown


def sendable(approved, plain, html):
    """Whether a draft of PLAIN and HTML may go out as APPROVED."""
    text = read(raw(plain, html))
    return text.says(approved) and text.agrees()


# --- what epistole builds always reads as itself ---


@pytest.mark.parametrize(
    "signature",
    [
        "",
        "<b>Sam Lee</b>",
        '<div dir="ltr"><div>Sam Lee</div><div><font color="#888888">PhD student</font></div>'
        '<div><a href="https://x.example" target="_blank">x.example</a> | '
        '<a href="https://x.example/cv">CV</a></div></div>',
        '<img width="96" height="40" src="https://x.example/logo.png" alt="Lab">',
        '<table cellpadding="0"><tbody><tr><td><img src="https://x.example/l.png"></td>'
        '<td>Sam<br>Lab</td><td style="padding-left:9px">555 0100</td></tr></tbody></table>',
    ],
)
@pytest.mark.parametrize(
    "body",
    [
        LETTER,
        "one line",
        "On Mon, A wrote:\n> old line\n> more\n>> older\n\nnew  text",
        "a < b && c > d &amp; <b>not a tag</b> <https://x.example>",
        "- one\n- two\n\n1. first\n2. second\n\n  indented\ttab",
        "mail me <a@b.example>\r\n\r\ncaf\u00e9 \u4f60\u597d \U0001f642 5*3 _x_",
        "ends with dashes\n--\nSam",
        "From: Ann <ann@x.example<mailto:ann@x.example>>",
        "name" + " " * 40 + "amount\tdue",
    ],
)
def test_a_draft_epistole_builds_passes_with_the_text_it_printed(body, signature):
    msg = mime.build(
        sender="a@example.com", to=["b@example.com"], subject="s", body=body, signature=signature
    )
    text = visible.read(server._read_raw(mime.encode(msg)))
    assert text.agrees() and text.says(text.plain)
    assert signature or text.says(body)


def test_random_bodies_pass_and_any_changed_word_is_refused():
    rng = random.Random(658)
    pieces = ["word", "not", "\n", "\n\n", " ", "  ", "> ", "<b>", "&nbsp;", "--", "- ", "*x*"]
    pieces += ["https://x.example", "<https://x.example/a>", "a@b.example", "\t", "'", "1. ", "."]
    for _ in range(300):
        parts = rng.choices(pieces, k=rng.randint(1, 25))
        body = "start " + "".join(parts)
        msg = mime.build(sender="a@example.com", to=["b@example.com"], subject="s", body=body)
        text = visible.read(server._read_raw(mime.encode(msg)))
        assert text.agrees() and text.says(body), body
        assert not text.says(body.replace("start", "stop")), body
        assert not text.says(body + " more"), body


# --- the same words, laid out by Gmail ---

GMAIL_EDITED = (
    '<div dir="ltr">Good morning Dr. Rivera,<div><br></div><div>I can&#39;t make&nbsp;Friday; '
    'Monday works.</div><div><br></div><div>The notes are at&nbsp;<a href="https://x.example/notes"'
    ' target="_blank">https://x.example/notes</a>.</div><div><br></div>'
    "<div>Best,</div><div>Sam<br></div></div>\r\n"
)
GMAIL_PLAIN = (
    "Good morning Dr. Rivera,\r\n\r\nI can't make Friday;\r\nMonday works.  \r\n\r\n"
    "The notes are at https://x.example/notes.\r\n\r\nBest,\r\nSam\r\n"
)


def test_a_draft_gmail_laid_out_again_passes():
    assert sendable(LETTER, GMAIL_PLAIN, GMAIL_EDITED)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Monday works", "Tuesday works"),  # one word
        ("can&#39;t", "can"),
        ("Friday; ", "Friday, "),  # punctuation
        ("<div>I can&#39;t make&nbsp;Friday; Monday works.</div><div><br></div>", ""),
        (";", "; "),  # inside the entity: "can&#39; t"
        ("works.</div><div><br></div>", "works.</div>"),  # a paragraph break
        ("Rivera,", "Rivera"),
        ('href="https://x.example/notes"', 'href="https://x.example/other"'),
        ("Sam<br>", "Sam<br>PS: more"),
    ],
)
def test_a_real_difference_in_the_html_is_refused(old, new):
    assert old in GMAIL_EDITED
    assert not sendable(LETTER, GMAIL_PLAIN, GMAIL_EDITED.replace(old, new, 1))


@pytest.mark.parametrize(
    ("old", "new"),
    [("Monday", "Tuesday"), ("Best,\r\n", ""), ("notes.\r\n\r\n", "notes.\r\n"), ("/notes", "/n")],
)
def test_a_real_difference_in_the_plain_part_alone_is_refused(old, new):
    text = read(raw(GMAIL_PLAIN.replace(old, new, 1), GMAIL_EDITED))
    assert text.says(LETTER) and not text.agrees()


def test_wrapping_spacing_and_line_ends_are_no_difference():
    assert sendable("a b c\n\nd", "a \r\nb  c\t\r\n\r\n\r\nd", "<div>a\n b c</div><br><p>d</p>")
    assert not sendable("a b", "a b", "ab")
    assert not sendable("ab", "ab", "a<br>b")


# --- links, images, emphasis, lists, quotes ---


def test_a_link_shows_its_target_unless_its_text_does():
    assert seen('<a href="https://x.example/a">notes</a>') == "notes <https://x.example/a>"
    assert seen('see <a href="https://x.example/">x.example</a>.') == "see x.example."
    assert seen('(<a href="mailto:a@b.example">a@b.example</a>)') == "(a@b.example)"
    assert seen('see<a href="https://x.example"> x.example </a>now') == "see x.example now"
    # A link whose text names another place shows both.
    assert seen('<a href="https://evil.example">https://x.example</a>') == (
        "https://x.example <https://evil.example>"
    )
    assert seen('<a href="https://x.example">not-x.example</a>') == (
        "not-x.example <https://x.example>"
    )
    assert seen('<a href="https://x.example/a"></a>') == "<https://x.example/a>"
    # So does one whose text runs on outside the link, or is not where the link goes.
    for html, shown in [
        ('<a href="https://x.example/1">https://x.example/1</a>2', "https://x.example/1 <%s>2"),
        ('https://pay.<a href="https://x.example">x.example</a>', "https://pay.x.example <%s>"),
        ('<a href="https://x.example">x.example</a>.evil', "x.example <%s>.evil"),
        ('pay.' + "<b>" * 60 + '<a href="https://x.example">x.example</a>' + "</b>" * 60,
         "pay.x.example <%s>"),
        ('<a href="https://here">here</a>', "here <%s>"),
        ('<a href="https://https://x.example">https://x.example</a>', "https://x.example <%s>"),
        ('<a href="https://a@x.example">a@x.example</a>', "a@x.example <%s>"),
        ('<a href="mailto:https://x.example">https://x.example</a>', "https://x.example <%s>"),
        ('<a href="https://x.example/a/">https://x.example/a</a>', "https://x.example/a <%s>"),
        ('<a href="https://x.example">https://y.example x.example</a>',
         "https://y.example x.example <%s>"),
    ]:  # fmt: skip
        link = re.search('href="([^"]*)"', html)
        assert link, f"the case holds no link: {html}"
        target = link[1]
        assert seen(html) == shown % target
        assert not sendable(shown.replace(" <%s>", ""), shown % target, html)


def test_a_link_target_is_part_of_the_text():
    mail = '<a href="mailto:ann@x.example">Ann</a>'
    assert sendable("Ann <ann@x.example>", "Ann <mailto:ann@x.example>", mail)
    html = '<div>The <a href="https://x.example/a">notes</a>.</div>'
    approved = "The notes <https://x.example/a>."
    assert sendable(approved, approved, html)
    assert not sendable("The notes.", approved, html)
    assert not sendable(approved, "The notes.", html)
    assert not sendable(approved, approved, html.replace("example/a", "example/b"))


def test_an_image_shows_its_text_and_source():
    html = 'Hi <img src="https://x.example/l.png" alt="Lab logo" width="9">'
    approved = "Hi [image: Lab logo <https://x.example/l.png>]"
    assert seen(html) == approved
    assert sendable(approved, approved, html)
    assert sendable(approved, "Hi [image: Lab logo]", html)  # as Gmail writes the plain part
    assert not sendable("Hi [image: Lab logo]", approved, html)
    assert not sendable(approved, "Hi [image: Lab]", html)
    assert not sendable("Hi", "Hi", html)


def test_emphasis_marks_are_accepted_only_around_emphasised_text():
    html = "<div>This is <b>very <i>late</i> </b>news</div>"
    for plain in ("This is very late news", "This is *very _late_* news"):
        assert sendable("This is very late news", plain, html)
        assert sendable(plain, plain, html)
    for plain in ("This *is* very late news", "This is *very late news", "This is very late* news"):
        assert not sendable("This is very late news", plain, html)
    assert not sendable("5*3", "5*3", "5<b>3</b>")
    assert not sendable("*.py and *.js", ".py and .js", "<b>.py and </b>.js")
    for plain in ("*a_ b", "*a*b", "*a* b c"):
        assert not read(raw(plain, "<b>a</b> b")).agrees()
    assert not read(raw("*a* _b*", "<b>a<br>b</b>")).agrees()


@pytest.mark.parametrize(
    ("html", "plain"),
    [
        ("<b>Note: </b>x", "*Note: *x"),
        ("<b>a<br>b</b>", "*a*\r\n*b*"),
        ('<b><a href="https://x.example">x.example</a></b>', "*x.example* <https://x.example>"),
        ("<b><i>*a*</i></b>", "*a*"),
    ],
)
def test_the_ways_a_plain_part_marks_emphasis(html, plain):
    assert read(raw(plain, html)).agrees()


def test_a_name_ends_a_link_target_only_when_it_is_the_target():
    for url in ("https://x.example/a_", "https://x.example/a*", "https://x.example/_a_"):
        assert sendable(url, url, f'<a href="{url}">{url}</a>')
    html = '<a href="https://x.example/a">https://x.example/a_</a>'
    assert seen(html) == "https://x.example/a_ <https://x.example/a>"
    assert seen('<a href="http://x.example">x.example</a>') == "x.example <http://x.example>"


@pytest.mark.parametrize(
    ("html", "plain"),
    [
        ("a" * 40_000, "a" * 40_000),
        ("<b>w</b> " * 20_000, "*w* " * 20_000),
        ("<b>" * 100 + "w" + "</b>" * 100, "*" * 99 + "w"),
        ("w" + "<wbr>w" * 40_000, "w" * 40_001),
        ("<b>" * 100 + "w" + "</b>" * 100, "*" * 100 + "w" + "*" * 100),
    ],
)
def test_a_long_text_is_compared_in_linear_time(html, plain):
    start = time.process_time()
    read(raw(plain, html)).agrees()
    assert time.process_time() - start < 5


def test_lists_and_quotes():
    assert seen("<div>Two:</div><ul><li>a</li><li><p>b</p></li></ul>end").split() == (
        "Two: - a - b end".split()
    )
    assert seen('<ol start="3"><li>a</li><li>b</li></ol>') == "3. a 4. b"
    assert seen("On Mon, A wrote:<blockquote>old<blockquote>older</blockquote></blockquote>") == (
        "On Mon, A wrote:\n\n> old\n\n> > older"
    )
    assert not sendable("yes\n\nold", "yes\n\nold", "yes<blockquote>old</blockquote>")


def test_the_cells_of_a_table_row_are_parted():
    row = (
        "<table{}><tr><td>Pay 10</td><td> </td><td>5<br><b>now</b></td></tr>"
        "<tr><td>a</td></tr></table>"
    )
    assert seen(row.format("")) == "Pay 10 | | 5 now a"
    assert seen(row.format("").replace("<br>", "<p>x</p>")) == "Pay 10 | | 5\n\nx\n\nnow a"
    for tight in (' cellpadding="0" cellspacing="0"', ' cellpadding="0"', ' cellspacing="1"'):
        with pytest.raises(visible.Unreadable, match="touch"):
            seen(row.format(tight))
    assert not sendable("Pay 10 5 now a", "Pay 10 | | 5 now a", row.format(""))
    days = "<table><tr><td>Free</td><td>%s</td><td>%s</td></tr><tr><td></td><td>x</td></tr></table>"
    assert seen(days % ("", "yes")) == "Free | | yes | x"
    assert seen(days % ("yes", "")) == "Free | yes | | x"
    assert seen(days % ("<p>yes</p>", "")) == "Free | yes | | x"
    listed = "<table><tr><td>a</td><td><ul><li><b>b</b></li></ul></td></tr></table>"
    assert sendable("a | - b", "a | - *b*", listed)


@pytest.mark.parametrize(
    ("html", "shown"),
    [
        ('<div>a</div><div style="margin-top:48px">b</div>', "a\n\nb"),
        ('<div style="padding:4px 0">a</div><div style="padding:4px 0">b</div>', "a\n\nb"),
        ('<div style="margin:0 0 7px">a</div><div>b</div>', "a b"),
        ('<div style="margin:0 0 7px">a</div><div style="margin:7px 0 0">b</div>', "a b"),
        ('<p style="margin:0">a</p><p style="margin:0">b</p>', "a b"),
        ('<p style="margin:0in 0in 8pt">a</p><p style="margin:0in 0in 8pt">b</p>', "a\n\nb"),
        (
            '<p style="margin:0">a</p><p style="margin:0">&nbsp;</p><p style="margin:0">b</p>',
            "a\n\nb",
        ),
        ("<div>a</div><div><br></div><div>b</div>", "a\n\nb"),
        (
            '<div style="max-width:300px"><div style="margin:0 48px">'
            '<div style="margin:0 48px">notable</div></div></div>',
            "notable",
        ),
        ('<ol dir="rtl"><li>\u05e9\u05dc\u05d5\u05dd</li></ol>', "1. \u05e9\u05dc\u05d5\u05dd"),
        ('a<table style="height:60px"><tr><td></td></tr></table>b', "a\n\nb"),
        ("<p>a</p><table><tr><td></td><td>b</td><td><p>c</p></td></tr></table>", "a\n\n| b | c"),
        (
            'a<table cellspacing="39"><tr><td>b</td></tr><tr><td>c</td></tr></table>d',
            "a\n\nb\n\nc\n\nd",
        ),
        ("a<div>&#xFEFF;</div>b", "a\n\nb"),
        ("a&#xFEFF;<div>b</div>", "a b"),
        ('a<table><tr><td height="20"></td></tr></table>b', "a\n\nb"),
        ("a" + '<div style="border-top:5px solid #fff">' * 2 + "b" + "</div>" * 2, "a\n\nb"),
        ('<table><tr><td>a</td></tr><tr><td height="60">b</td></tr></table>', "a\n\nb"),
    ],
)
def test_a_paragraph_break_is_a_gap_the_reader_sees(html, shown):
    assert seen(html) == shown


def test_quoted_mail_from_other_programs_is_read():
    apple = (
        '<div dir="auto" style="overflow-wrap:break-word;-webkit-nbsp-mode:space;line-break:'
        'after-white-space">Yes.<div><br><blockquote type="cite"><div>Coming?</div></blockquote>'
        "</div></div>"
    )
    assert seen(apple) == "Yes.\n\n> Coming?"
    outlook = (
        '<div lang="EN-US" link="#0563C1" vlink="#954F72" style="word-wrap:break-word">'
        '<p class="MsoNormal" style="margin:0in;line-height:107%;font-size:11pt;font-family:'
        'Aptos,sans-serif">See https://<wbr>x.example/<wbr>a-long-page</p></div>'
    )
    assert seen(outlook) == "See https://x.example/a-long-page"


def test_a_quote_keeps_its_own_signature():
    html = (
        '<div dir="ltr">Yes.</div><br><blockquote class="gmail_quote" style="margin:0px 0px 0px '
        '0.8ex;border-left:1px solid rgb(204,204,204);padding-left:1ex"><div>Coming?</div><br>'
        '<span class="gmail_signature_prefix">-- </span><br><div class="gmail_signature">Ann</div>'
        "</blockquote>"
    )
    plain = "Yes.\r\n\r\n> Coming?\r\n>\r\n> --\r\n> Ann\r\n"
    assert sendable(plain, plain, html)
    unprefixed = html.replace('<span class="gmail_signature_prefix">-- </span><br>', "")
    assert sendable(plain, plain, unprefixed)


@pytest.mark.parametrize(
    "style",
    [
        "margin:0 0 0 .8ex;border-left:1px #ccc solid;padding-left:1ex",
        "margin:0px 0px 0px 0.8ex;border-left-width:1px;border-left-style:solid;"
        "border-left-color:rgb(204,204,204);padding-left:1ex",
        "border:none;border-left:solid #CCCCCC 1.0pt;padding:0in 0in 0in 6.0pt;"
        "margin-left:4.8pt;margin-right:0in",
        "margin:0;border-width:0 0 0 1px;border-style:solid;border-color:#ccc",
        "margin:0;border-style:solid;border-width:0 2px 0",  # the left takes the right one's
        "margin:0;border:solid",
        "margin:0 40px;border:none;padding:0",
        "margin:0;padding:0 1em",
    ],
)
def test_the_ways_a_quote_is_set_off(style):
    grey = '<table><tr><td bgcolor="#d9d9d9">x</td></tr></table>'
    assert seen(f'{grey}yes<blockquote style="{style}">old</blockquote>') == "x yes\n\n> old"


def test_quotes_and_rules_as_mail_programs_write_them():
    rtl = "border-right:1px solid #ccc;padding-right:1ex;margin:0 .8ex 0 0"
    quote = f'<div dir="rtl"><blockquote style="{rtl}">\u05dc\u05d0</blockquote></div>'
    assert seen(quote) == "> \u05dc\u05d0"
    for rule in ('style="display:inline-block;width:98%" tabindex="-1"', 'size="1" width="100%"'):
        assert seen(f"a<hr {rule}>b") == "a\n\nb"
    assert seen('<ul type="disc"><li>a</li></ul>') == "- a"
    # What an Apple Mail quote may hold inside a Gmail one.
    bar = '<blockquote style="margin:0 0 0 .8ex;border-left:1px #ccc solid;padding-left:1ex">'
    for line in (
        '<p style="margin-left:0.5in">b</p>',
        '<div style="max-width:600px;margin:0 auto">b</div>',
        '<div align="center">b</div>',
        "<div>" + "&nbsp;" * 8 + "b</div>",
    ):
        quoted = (
            f'Hi{bar}On Monday:<blockquote type="cite"><p>a</p>{line}</blockquote></blockquote>'
        )
        assert "> > a\n" in seen(quoted)
    outlook = '<div style="border:none;border-left:solid blue 1.5pt;padding:0 0 0 4pt">a'
    assert seen(f"{outlook}{bar}b</blockquote></div>") == "a\n\n> b"
    mixed = '<blockquote type="cite"><div dir="auto">a</div></blockquote>'
    assert seen(f'<div align="right">x</div>{mixed}') == "x\n\n> a"
    assert seen('<span style="font-size:9px">Now </span><font size="7">PAY</font>') == "Now PAY"
    assert sendable("at 9:00 AM", "at 9:00 AM", "at 9:00\u202fAM")


def test_an_answer_does_not_pass_as_quoted_text():
    approved = "> Can you pay?\n> Yes, I will."
    apart = "> Can you pay?\nYes, I will."
    for html in (
        "&gt; Can you pay?<br>Yes, I will.",
        " &gt; Can you pay?<br>Yes, I will.",
        "&nbsp;&gt; Can you pay?<br>Yes, I will.",
        "<b>&gt; Can you pay?</b><br>Yes, I will.",
        "<blockquote>Can you pay?</blockquote>Yes, I will.",
    ):
        assert not sendable(approved, approved, html)
        assert sendable(apart, apart, html)
    quote = "<blockquote>Can you pay?<br>Yes, I will.</blockquote>"
    assert not sendable(approved, " > Can you pay?\nYes, I will.", quote)


def test_a_quoted_reply_is_part_of_the_text():
    quote = (
        '<div dir="ltr">Yes.</div><br><div class="gmail_quote"><div dir="ltr" class="gmail_attr">'
        'On Mon, Jan 5, 2026 at 9:00 AM Ann &lt;<a href="mailto:ann@x.example">ann@x.example</a>'
        '&gt; wrote:<br></div><blockquote class="gmail_quote" style="margin:0px 0px 0px 0.8ex;'
        'border-left:1px solid rgb(204,204,204);padding-left:1ex"><div dir="ltr">Coming?</div>'
        "</blockquote></div>"
    )
    plain = (
        "Yes.\r\n\r\nOn Mon, Jan 5, 2026 at 9:00 AM Ann <ann@x.example>\r\nwrote:\r\n\r\n> Coming?"
    )
    assert sendable(plain, plain, quote)
    assert not sendable("Yes.", plain, quote)


def test_a_signature_gmail_marks_reads_like_its_plain_form():
    prefix = '<span class="gmail_signature_prefix">-- </span><br>'
    sig = '<div dir="ltr" class="gmail_signature" data-smartmail="gmail_signature">Sam</div>'
    for html in (f"Hi<br><br>{sig}", f"Hi<div><br></div>{prefix}{sig}"):
        assert sendable("Hi\n\n-- \nSam", "Hi\r\n\r\n-- \r\nSam", html)
        assert not sendable("Hi", "Hi", html)
        assert not sendable("Hi\n\n-- \nSam", "Hi", html)
    assert seen('foo<span class="gmail_signature">bar</span>') == "foobar"
    # The HTML shows no "--", so a text without it is no difference.
    bare = '<div>Hi</div><div><br></div><div class="gmail_signature"><b>Sam</b></div>'
    assert seen(bare) == "Hi\n\nSam"
    assert sendable("Hi\n\nSam", "Hi\n\n-- \nSam", bare)
    assert not sendable("Hi\n\n-\n\nSam", "Hi\n\nSam", bare)
    quoted = f"<div>Hi</div><blockquote>{bare}</blockquote>"
    assert sendable("Hi\n\n> Hi\n>\n> Sam", "Hi\n\n> Hi\n>\n> --\n> Sam", quoted)
    assert seen('Hi<div class="gmail_signature"><br></div>') == "Hi"
    indented = 'Hi<br><br><div class="gmail_signature"><blockquote>Sam</blockquote></div>'
    assert sendable("Hi\n\n> Sam", "Hi\n\n-- \n> Sam", indented)
    # Right below the text there is no break, so no "--" stands for one.
    assert seen('Hi<div class="gmail_signature">Sam</div>') == "Hi Sam"
    twice = "Hi<br><br>--<br><br>" + '<div class="gmail_signature">Sam</div>'
    assert sendable("Hi\n\n--\n\n-- \nSam", "Hi\n\n--\n\n-- \nSam", twice)


# --- words the reader would not see as approved ---

HIDDEN_STYLES = [
    "display:none", "visibility:hidden", "opacity:0", "opacity:0.01", "font-size:0",
    "font-size:1px", "color:#fff", "color:white", "color:transparent",
    "color:rgba(0,0,0,0.05)", "color:#fefefe",
    "background-color:#000", "background:black", "position:absolute", "left:-9999px",
    "text-indent:-9999px", "margin-left:-500px", "margin-left:9999px",
    "max-height:0;overflow:hidden", "max-height:0", "height:2px", "width:0", "max-width:1px",
    "border-left:9999px solid", "background-color:#000;background:#fff;color:#fff",
    "height:0;overflow:hidden", "clip-path:inset(100%)",
    "transform:scale(0)", "zoom:0",
    "text-decoration:line-through", "text-decoration-line:line-through", "letter-spacing:-1em",
    "line-height:0", "text-transform:uppercase", "direction:rtl", "unicode-bidi:bidi-override",
    "font-family:Wingdings", "mso-hide:all", "float:right", "display:inline-flex",
    "-webkit-text-fill-color:white", "color:var(--x)", "color:#000;color:#fff", "color:blakc",
    "color:#000!important", "dis\\play:none", "background:url(x.png)", "font:0/0 a", "content:none",
    "font-size:2em;font-size:0", "filter:opacity(0)", "content-visibility:hidden", "margin:0 -9px",
]  # fmt: skip


@pytest.mark.parametrize("style", HIDDEN_STYLES)
def test_text_a_style_could_hide_is_refused(style):
    reason = "style that could hide|colour|right to left"
    with pytest.raises(visible.Unreadable, match=reason):
        seen(f'<div>We do <span style="{style}">not</span> agree</div>')


# Each of these showed a reader other words than it reported, in Chromium, in an earlier version.
SHOWN_OTHERWISE = [
    """<span style="color:#fff;font-family:';background-color:#000;font-style:'">not</span>""",
    '<span style="color:#fff;font-style:(;background-color:#000;font-weight:)">not</span>',
    '<span bgcolor="#000000" style="color:#fff">not</span>',
    '<font color="#ffffff"><span color="#000000">not</span></font>',
    '<span style="color:#fff;background-color:rgb(0 0, 0)">not</span>',
    '<span style="color:#fff;background:#000 initial">not</span>',
    '<span style="font-size:\uff11\uff13px">not</span>',
    '<table bgcolor="rgb(255,255,255)"><tr><td>not</td></tr></table>',
    '<div style="background:#000;color:rgba(255,255,255,.3)">not</div>',
    '<div style="background:#000;color:#fff">x<span style="background:#fff">not</span></div>',
    '<font size="1"><span style="font-size:0.15em">not</span></font>',
    '<span style="text-decoration:underline;text-underline-offset:-4px">not</span>',
    '<span style="border:1px solid;border-image:linear-gradient(#000,#000) 1 fill">not</span>',
    '<div style="border-left:200in solid #fff">not</div>',
    '<div style="border-left:1e5px solid #fff">not</div>',
    '<div style="min-width:99999px;text-align:right">not</div>',
    '<div style="width:50px;white-space:nowrap">We do not agree</div>',
    '<table><tr><td style="max-width:0;white-space:nowrap">not</td><td>x</td></tr></table>',
    '<div style="line-height:9px"><span style="font-size:30px">a<br>b</span></div>',
    '<div style="line-height:100%"><span style="font-size:30px">a<br>b</span></div>',
    '<table><tr><td rowspan="2">a</td></tr><tr><td colspan="2">b</td></tr></table>',
    '<div>We do<table align="right"><tbody><tr><td>not</td></tr></tbody></table>agree</div>',
    '10<span style="font-size:9px;vertical-align:top">2</span>',
    '<div>\u05d0</div><div dir="rtl">10 - 20</div>',
    '<div dir="rtl">\u05d0 <span dir="ltr">We do</span> <span dir="ltr">not agree</span></div>',
    '<table dir="rtl"><tr><td dir="ltr">not</td><td dir="ltr">agree</td></tr></table>',
    '<div style="margin-top:9999px">not</div>',
    "a" + "<br>" * 200 + "not",
    "a" + '<div style="padding-top:48px"></div>' * 50 + "not",
    '<table><tr><td height="999"></td></tr><tr><td height="999">x</td></tr>'
    '<tr><td height="999"></td></tr><tr><td height="999"></td></tr></table>not',
    "a" + "&nbsp;" * 200 + "not",
    "a" + ("<b>" + "&nbsp;" * 60 + "</b>") * 3 + "not",
    'not<br><span style="padding:30px;background:#fff">x</span>',
    'not<br><span style="padding:0 0 9px">x</span>',
    'not<br><span style="font-size:48px;padding:.2em 0">x</span>',
    'not<br><span style="font-size:48px;border:.3em solid #fff">x</span>',
    'not<br><span style="border:5px solid #fff">x</span>',
    '<table><tr><td><div style="max-width:300px">x</div></td><td>y</td></tr></table>',
    '<ul><li style="font-size:0"><span style="font-size:13px">a</span></li></ul>',
    '<meta http-equiv="refresh" content="0;url=https://x.example">x',
    '<a href="https://x.example/a&#8203;b">x</a>',
    'We do <span style="border-top:2px solid #000"><font size="7">not</font></span> agree',
    'a<br><span style="border-top:1px solid;padding-top:4px">xxx</span>',
    '<div style="line-height:1">not<br><span style="font-size:48px;background:#fff">x</span></div>',
    '<div style="line-height:11px">not<br><span style="background:#fff">x</span></div>',
    'Pay $10<span style="padding-left:20px">50</span>',
    'now<span style="margin-left:5px">here</span>',
    '$1<span style="border-left:2px solid #000">00</span>',
    '<div dir="auto">\u05d0<br>10 - 20</div>',
    '<div dir="auto">10 - 20<br>\u05d0</div>',
    '<div dir="auto">\u05d0<table><tr><td>a</td><td>b</td></tr></table></div>',
    '<div dir="rtl"><table><tr><td><div dir="ltr">a</div></td></tr></table></div>',
    '<div dir="rtl" style="white-space:pre-wrap">\u05d0\n10 - 20</div>',
    '<div style="font-family:Symbol MT">x</div>',
    '<div style="font-family:Adobe Blank,Arial">x</div>',
    "x</ hidden >y",
    '<table><tr><td width="1" style="word-break:break-all">notable</td></tr></table>',
    '<img src="https://x.example/a" alt="a &lt;https://y.example&gt;] [image: b">',
    "not <wbr>able",
    "not<wbr> able",
    "we-will-definitely-not-<wbr> pay",
    '<table><tr><td width="1">not<wbr>able</td></tr></table>',
    'We do<span style="font-size:48px">' + "&nbsp;" * 40 + "</span>not agree",
    "We do" + "&#8199;" * 40 + "not agree",
    "We agree." + "<br>&nbsp;" * 200 + "<br>Unless",
    '<div style="font-size:48px;line-height:3">a' + "<br>" * 20 + "b</div>",
    '<div style="font-size:40px;line-height:48px"><h1><span style="font-size:9px;line-height:1.2">'
    'not</span><br><span style="background:#fff">agree</span></h1></div>',
    '<div style="font-size:9px"><h6>not</h6></div>',
    '<div style="font-size:9px"><code>not</code></div>',
    '<div style="max-width:300px;overflow-wrap:break-word"><div style="margin:0 48px">'
    '<div style="margin:0 48px">notable</div></div></div>',
    '<ol start="1000" style="font-size:9px;padding-left:3em"><li style="font-size:16px">x</li>'
    "</ol>",
    'yes<blockquote style="margin:0;border-left:1px solid #000;border-left-style:1px">old'
    "</blockquote>",
    'yes<blockquote style="margin:0;border-left:solid solid">old</blockquote>',
    '<div dir="rtl"><ol style="padding-right:0"><li>\u05e9\u05dc\u05d5\u05dd</li></ol></div>',
    'yes<blockquote style="margin:0;border-left:1px solid #000;border-width:1px 1px 1px 0">old'
    "</blockquote>",
    'yes<div style="background:#ddd"><blockquote style="margin:0;border-left:1px solid #ccc">old'
    "</blockquote></div>",
    '<table><tr><td height="300" valign="bottom">We do</td><td>not agree</td></tr></table>',
    '<table><tr><td valign="bottom">We do</td><td style="vertical-align:top">not agree</td></tr>'
    "</table>",
    'yes<blockquote style="margin:0;padding:0">old</blockquote>',
    'yes<ol style="padding:0"><li>x</li></ol>',
    '<a href="https://x.example/?a=1&copy=2">x</a>',
    '<a href="https://x.example/?a=1&copyx;">x</a>',
    '<ol start="1500" style="font-size:48px"><li>x</li></ol>',
    '<ol start="150000" style="padding-left:16px"><li>x</li></ol>',
    'a<table><tr><td valign="bottom">b</td><td>' + "<br>" * 90 + "</td></tr></table>",
    "<table><tr><td>a</td><td>" + '<div style="padding-top:48px"></div>' * 6 + "</td></tr></table>",
    "a" + '<hr style="border:5px solid #fff">' * 100 + "b",
    'yes<blockquote style="margin:0;border-left:1px solid #fff">old</blockquote>',
    'yes<blockquote style="margin:0;border:0 solid">old</blockquote>',
    'yes<blockquote style="margin:0;border-left:0 solid #000">old</blockquote>',
    'yes<blockquote style="margin:0;border-left-width:1px">old</blockquote>',
    'yes<blockquote style="margin:0;margin:initial 40px">old</blockquote>',
    '<p style="margin:0;margin:20px initial">x</p>',
    '<div style="padding:auto">x</div>',
    "not&#11;able",
    "$10&shy;50",
    "We owe&#x1680;500.",
    'not<hr style="display:inline;border:0">able',
    'not<hr style="display:inline-block;border:0">able',
    'not<hr style="display:inline-block;width:98%;width:auto" width="1">able',
    '<div style="font-size:9px"><h1 style="font-size:100%"><span style="font-size:36px">not</span> '
    '<span style="font-size:36px">able</span></h1></div>',
    '<div style="font-size:9px"><font size="7">not</font>'
    '<span style="font-size:24px;font-size:inherit"> </span><font size="7">able</font></div>',
    '<font size="7">not<font size="5">&thinsp;</font>able</font>',
    '<div style="font-size:9px"><table><tr><td><h1>not<span style="font-size:9px"> </span>able</h1>'
    "</td></tr></table></div>",
    '<div style="font-size:40px"><div style="margin-left:1em">a</div></div>'
    "<blockquote>b</blockquote>",
    '<div style="font-size:40px">&emsp;a</div><blockquote>b</blockquote>',
    '<table cellspacing="39"><tr><td>a</td></tr></table><blockquote>b</blockquote>',
    "<ul>a</ul><blockquote>b</blockquote>",
    "<ul><div>a</div></ul><blockquote>b</blockquote>",
    "<ul><li><p>a</p><p>b</p></li></ul><blockquote>c</blockquote>",
    '<center><div style="max-width:300px" align="left">a</div></center><blockquote>b</blockquote>',
    '<div align="center"><table width="400"><tr><td align="left">a</td></tr></table></div>'
    "<blockquote>b</blockquote>",
    '<div style="border-left:1px solid #ccc;padding-left:1ex">a</div>'
    '<blockquote style="margin:0;border-left:1px solid #ccc;padding-left:1ex">b</blockquote>',
    '<table><tr><td style="padding-bottom:47px">We do</td><td>not agree</td></tr></table>',
    '<blockquote dir="rtl" style="margin:0;border-right:1px solid #ccc"><div dir="ltr">b</div>'
    "</blockquote>",
    "not&hairsp;able",
    '<div style="font-size:48px">not<span style="font-size:9px"> </span>able</div>',
    '<h1>not<font size="1"> </font>able</h1>',
    '<font size="7">$1<font size="1">.</font>50</font>',
    '<div data-a=="><b>We will not pay.</b><i data-b=">We agree.</div>',
    '<ol start=="5"><li>x</li></ol>',
    '<ol type="disc"><li>x</li></ol>',
    '<div style="text-align:right">a<blockquote style="margin:0 0 0 16px">b</blockquote></div>',
    '<div align="center">a<blockquote>b</blockquote></div>',
    "<center>a<blockquote>b</blockquote></center>",
    'a<blockquote><p align="right">b</p></blockquote>',
    '<div dir="rtl"><blockquote style="margin:0 0 0 40px">\u05dc\u05d0</blockquote></div>',
    '<div style="margin-left:40px">a</div><blockquote style="margin:0 40px">b</blockquote>',
    '<div style="max-width:300px;margin:0 auto">a</div><blockquote>b</blockquote>',
    "<table><tr><td>&nbsp;</td><td>a</td></tr></table><blockquote>b</blockquote>",
    "&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;a<blockquote>b</blockquote>",
    '<ol start="25"><li dir="rtl">\u05e9\u05dc\u05d5\u05dd</li></ol>',
    '<table><tr><td height="60">We do</td><td valign="top">not agree</td></tr></table>',
    '<table><tr><td style="padding-top:30px">We do</td><td>not agree</td></tr></table>',
    'a<hr style="border:0;margin:0">b',
    'a<hr style="display:inline-block;width:5%">b',
    '<div style="line-height:12px;border-bottom:5px solid #000">1,500</div>',
    "yes<bloc\u212aquote>old</bloc\u212aquote>",
    "yes<blockquote>old</bloc\u212aquote>",
    "yes<bloc\u212aquote>old</blockquote>",
    '<div style="max-width:300px;overflow-wrap:break-word;font-size:48px">'
    '<div style="margin-left:3em;margin-right:1.6em">www</div></div>',
    'x</b title="y">',
    '<h1><ol start="110"><li>copies</li></ol></h1>',
    '<div style="max-width:300px;overflow-wrap:break-word">'
    + '<div style="border-left:5px solid #fff">' * 40
    + "notable"
    + "</div>" * 41,
    '<div style="max-width:300px;overflow-wrap:break-word;font-size:48px">'
    + '<div style="margin-left:48px">' * 3
    + "<h1>We are notable</h1>"
    + "</div>" * 4,
    '<div style="max-width:300px;overflow-wrap:break-word;font-size:48px">'
    '<div style="margin-left:3em;margin-right:1.6em">notable</div></div>',
    '<html style="font-size:9px"><body>a <span style="font-size:.5625rem">b</span></body></html>',
    'yes<blockquote style="margin:0;border-style:none none none solid;border-width:0">old'
    "</blockquote>",
    "not&#xFFFE;able",
    '<a href="https://x.example/a&#11;b">x</a>',
    "a\x0cb",
]


@pytest.mark.parametrize("html", SHOWN_OTHERWISE)
def test_markup_that_once_showed_other_words_is_refused(html):
    with pytest.raises(visible.Unreadable):
        seen(html)


def test_ordinary_pages_are_read():
    html = (
        '<!DOCTYPE html>\n<html>\n<head>\n<meta charset="utf-8">\n</head>\n<body>\n<p>a</p>\n'
        '<div class="gmail_attr"><b dir="auto">Ann</b> <span dir="ltr">b</span><br/></div>'
        '<img src="https://x.example/i.png" style="display:inline-block">\n</body>\n</html>\n'
    )
    assert seen(html) == "a\n\nAnn b [image: <https://x.example/i.png>]"


def test_shrinking_and_indenting_step_by_step_is_refused():
    for style in ("font-size:0.5em", "font-size:50%", "margin-left:150px"):
        with pytest.raises(visible.Unreadable):
            seen(f'<div style="{style}">' * 4 + "x" + "</div>" * 4)


HIDDEN_MARKUP = [
    "a<!-- not -->b", "<!--[if mso]>x<![endif]-->", "<style>.x{display:none}</style>x",
    "<title>x</title>y", "<template>x</template>", "<s>old</s>", "<del>old</del>", "10<sup>2</sup>",
    '<div hidden="">x</div>', '<span title="x">y</span>', '<div aria-label="x">y</div>',
    '<div onclick="x">y</div>', "<svg><text>x</text></svg>", "<input value='x'>",
    "<bdo dir='rtl'>x</bdo>", "<button>x</button>", "<details>x</details>", "<iframe></iframe>",
    '<font color="white">x</font>', '<b style="display:inline-block">not </b>able',
    '<i style="display:inline-block"><b>not </b></i>able',
    '<font face="Webdings">x</font>', '<table><tr><td bgcolor="black">x</td></tr></table>',
    '<div dir="rtl">10 - 20</div>', '<img src="data:image/png;base64,AA==">', "<img alt='x'>",
    '<a href="java script:x">y</a>', "<a href=''>y</a>", "x\u202ey", "x\u200ey",
    "x\ue000y", "x\x07y",
    "not<wbr>\nable", "not\u200b\nable", '<ol type="a"><li>x</li></ol>', "x <b", "x<",
    '<div class="a" class="b">x</div>', '<div class="a\x0cb">x</div>', "<div/>x</div>",
    '<div style="margin:0&nbsp;0">x</div>', '<table style="border-spacing:99px"></table>x',
    '<div dir="rtl"><span dir="ltr">x</span></div>', '<div>\u05d0 <span dir="ltr">x</span></div>',
    '<div style="margin-left:100px">x</div>',
    '<div style="margin-left:48px">' * 11 + "x" + "</div>" * 11,
]  # fmt: skip
MISPLACED = [
    "<div>x", "x</div>", "<b><i>x</b></i>", "<div/>x", "<p>a<div>b</div></p>", "<li>x</li>",
    "<table>x<tr><td>y</td></tr></table>", "<tr><td>x</td></tr>", "<td>x</td>",
    "<table><tr><td>x</td></tr><thead><tr><td>y</td></tr></thead></table>",
    "<table><tfoot><tr><td>x</td></tr></tfoot></table>",
    "<a href='https://x'><a href='https://y'>x</a></a>",
    "<h1><h2>x</h2></h1>", "x<body>y</body>", "<html><body>x</body></html>y", "<body>x</body><br>",
    "<head>x</head>",
    "<div><body style='color:red'>x</body></div>", '<div dir="rtl"><table></table>\u05d0</div>',
]  # fmt: skip


@pytest.mark.parametrize("html", HIDDEN_MARKUP + MISPLACED)
def test_markup_whose_effect_is_not_known_is_refused(html):
    with pytest.raises(visible.Unreadable):
        seen(html)


def test_hidden_words_the_approved_text_does_not_hold_are_refused_by_name():
    # Every word is reported, so an unapproved one differs even where nothing hides it.
    html = 'Hi<div class="hidden" id="x">secret</div>'
    assert seen(html) == "Hi secret" and not sendable("Hi", "Hi", html)


def test_ordinary_mail_styles_are_read():
    html = (
        '<div style="font-family:Arial,&quot;Segoe UI Symbol&quot;,sans-serif;font-size:small;'
        'color:rgb(34,34,34);background-color:rgb(255,255,255);line-height:1.5;margin:0 0 1em">a'
        "</div>"
        '<table border="0" style="border-collapse:collapse"><tbody><tr>'
        '<td style="background:#e8f0fe;color:#222;padding:8px 16px;vertical-align:top">'
        '<a href="https://x.example" style="color:steelblue;display:block;text-decoration:none">'
        "b</a></td>"
        "</tr></tbody></table>"
        '<p style="white-space:pre-wrap;word-spacing:0px;-webkit-text-stroke-width:0px">c\n\nd</p>'
        '<div style="line-height:18px;padding:3pt 0in 0in">'
        'e<i style="padding:0;border:none">f</i></div>'
        '<div style="max-width:600px;height:auto;border-left:1px solid rgb(204,204,204)"></div>'
        '<div dir="rtl">\u05e9\u05dc\u05d5\u05dd</div>'
    )
    assert seen(html) == "a\n\nb <https://x.example>\n\nc\n\nd\n\nef \u05e9\u05dc\u05d5\u05dd"


def test_invisible_characters_that_change_no_word_are_dropped():
    assert sendable("not able", "not able", "\ufeffnot\u00a0ab\u2060le")
    assert sendable("not able", "not ab\u200ble", "not able")
    assert sendable("caf\u00e9", "cafe\u0301", "caf\u00e9")
    assert not sendable("pay", "pay", "p\u0430y")  # a Cyrillic letter


# --- the MIME parts ---

HTML = "Content-Type: text/html; charset=utf-8\r\n\r\n<div>hi</div>\r\n"
PLAIN = "Content-Type: text/plain; charset=utf-8\r\n\r\nhi\r\n"


def multi(kind, *parts, params=""):
    b = f"b{abs(hash((kind, parts))) % 10**8}"
    body = "".join(f"--{b}\r\n{p}" for p in parts)
    return f'Content-Type: multipart/{kind}; boundary="{b}"{params}\r\n\r\n{body}--{b}--\r\n'


FILE = (
    'Content-Type: image/png\r\nContent-Disposition: inline; filename="a.png"\r\n'
    "Content-Transfer-Encoding: base64\r\n\r\nAAAA\r\n"
)


@pytest.mark.parametrize(
    "source",
    [
        multi("alternative", PLAIN, HTML),
        multi("mixed", multi("alternative", PLAIN, HTML), FILE),
        multi("alternative", PLAIN, multi("related", HTML, FILE)),
        multi("related", multi("alternative", PLAIN, HTML), FILE),
    ],
)
def test_the_shapes_gmail_and_epistole_store_are_read(source):
    text = read("Subject: x\r\n" + source)
    assert text.says("hi") and text.agrees()


@pytest.mark.parametrize(
    "source",
    [
        PLAIN,
        HTML,
        multi("alternative", PLAIN),
        multi("alternative", HTML),
        multi("mixed", PLAIN, HTML),
        multi("alternative", PLAIN, PLAIN, HTML),
        multi("alternative", PLAIN, HTML, HTML),
        multi("alternative", PLAIN, HTML, "Content-Type: text/x-amp-html\r\n\r\nother\r\n"),
        multi("alternative", PLAIN, HTML, FILE),
        multi("mixed", multi("alternative", PLAIN, HTML), PLAIN),
        multi("mixed", multi("alternative", PLAIN), multi("alternative", HTML)),
        multi("mixed", multi("alternative", PLAIN, HTML), "Content-Type: image/png\r\n\r\nx\r\n"),
        multi(
            "mixed",
            multi("alternative", PLAIN, HTML),
            "Content-Type: message/rfc822\r\n\r\n" + PLAIN,
        ),
        multi("alternative", PLAIN, multi("related", FILE, HTML)),
        multi("alternative", PLAIN, multi("related", HTML, FILE, params='; start="<x>"')),
        multi("digest", multi("alternative", PLAIN, HTML)),
        multi("alternative", PLAIN, HTML).replace("\r\n\r\n--b", "\r\n\r\nstray\r\n--b", 1),
        multi("alternative", PLAIN, HTML) + "stray\r\n",
        multi("alternative", PLAIN, HTML).rsplit("--b", 1)[0],
        multi("alternative", PLAIN, "Content-Type: text/plain\r\n" + HTML),
        multi("alternative", PLAIN, HTML.replace("\r\n", "\r\nContent-Type: text/html\r\n", 1)),
    ],
)
def test_a_draft_that_is_not_one_text_in_two_versions_is_refused(source):
    with pytest.raises(visible.Unreadable):
        read("Subject: x\r\n" + source)


def encoded(encoding, data, charset="utf-8"):
    head = f"Content-Type: text/plain; charset={charset}\r\nContent-Transfer-Encoding: {encoding}"
    return read(raw("@@", "<div>h\u00e9 =</div>", plain_head=head).encode().replace(b"@@", data))


@pytest.mark.parametrize(
    ("encoding", "data", "charset"),
    [
        ("quoted-printable", b"h=C3=A9 =\r\n=3D", "utf-8"),
        ("base64", base64.encodebytes("h\u00e9 =".encode()), "utf-8"),
        ("8bit", "h\u00e9 =".encode(), "utf-8"),
        ("8bit", "h\u00e9 =".encode("latin-1"), "iso-8859-1"),
    ],
)
def test_the_usual_encodings_are_read(encoding, data, charset):
    text = encoded(encoding, data, charset)
    assert text.agrees() and text.says("h\u00e9 =")


@pytest.mark.parametrize(
    ("encoding", "data", "charset"),
    [
        ("x-uuencode", b"hi", "utf-8"),
        ("rot13", b"hi", "utf-8"),
        ("quoted-printable", b"h=ZZ", "utf-8"),
        ("quoted-printable", "h\u00e9".encode(), "utf-8"),
        ("base64", b"aGk=aGk=", "utf-8"),
        ("base64", b"aGk!", "utf-8"),
        ("8bit", b"h\xe9", "utf-8"),
        ("8bit", b"h\xe9", "us-ascii"),
        ("7bit", b"+AGg-", "utf-7"),
        ("7bit", b"hi", "nonsense"),
        ("7bit", b"hi", 'utf-8; format=flowed; delsp="yes"'),
    ],
)
def test_an_encoding_that_cannot_be_read_is_refused(encoding, data, charset):
    with pytest.raises(visible.Unreadable):
        encoded(encoding, data, charset)


def test_the_first_difference_is_shown_and_look_alikes_are_spelled_out():
    text = read(raw("a big dog", '<b>a</b> <a href="https://x.example">x.example</a> big cat'))
    assert text.difference("*a* x.example <https://x.example> big cow") == (
        "approved 's://x.example> big cow', HTML 'a x.example big cat'"
    )
    assert text.difference() == "plain text 'a big dog', HTML 'a x.example big cat'"
    assert "\\u0430" in read(raw("x", "p\u0430y")).difference("pay")
    assert read(raw("x", "a b")).difference("a") == "approved 'a', HTML 'a b'"
