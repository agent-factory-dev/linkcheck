import errno
import io
import json
import os
import string
import subprocess
import sys
from email.message import Message
from importlib.metadata import version
from pathlib import Path
from urllib.request import HTTPSHandler
from urllib.response import addinfourl

import pytest

from linkcheck.cli import main

# The installed command, for tests that need a process with real pipes.
LINKCHECK = Path(sys.executable).parent / "linkcheck"


def test_lists_the_links_of_a_file(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("See [a](https://example.com/a) and [b](docs/b.md).\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: https://example.com/a\n{page}:1: docs/b.md\n"


@pytest.mark.parametrize(
    "title",
    ['"B"', "'B'", "(B)", r'"a (b) \"c\""', r"'it\'s'", r"(a \) b)"],
)
def test_lists_a_link_with_a_title_by_its_target_only(tmp_path, capsys, title):
    page = tmp_path / "page.md"
    page.write_text(
        f"[a](https://a.example) and [b](https://b.example {title}) and [c](docs/c.md)\n",
        encoding="utf-8",
    )

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == (
        f"{page}:1: https://a.example\n{page}:1: https://b.example\n{page}:1: docs/c.md\n"
    )


@pytest.mark.parametrize(
    "link",
    ["[a]( b.md)", "[a](b.md )", "[a]( b.md )", "[a](  b.md  )", '[a]( b.md "Title" )'],
)
def test_spaces_around_the_address_are_not_part_of_it(tmp_path, capsys, link):
    page = tmp_path / "page.md"
    page.write_text(f"[one](1.md) and {link} and [two](2.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: 1.md\n{page}:1: b.md\n{page}:1: 2.md\n"


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        (r"\[text](a.md)", []),
        (r"\\[text](b.md)", ["b.md"]),
        (r"\\\[text](a.md)", []),
        (r"\\\\[text](b.md)", ["b.md"]),
        (r"\[not a link](a.md) and \\[a link](b.md)", ["b.md"]),
        (r"[a](a.md)\[b](b.md)\\[c](c.md)", ["a.md", "c.md"]),
        (r"[a](a.md) ![b](b.png) \[c](c.md) [d](d.md)", ["a.md", "b.png", "d.md"]),
    ],
)
def test_an_escaped_bracket_does_not_start_a_link(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)


@pytest.mark.parametrize(
    ("text", "links"),
    [
        (r"[a\](a.md)", []),
        (r"[a \] b](b.md)", ["1: b.md"]),
        (r"[a\\](b.md)", ["1: b.md"]),
        (r"[a\\\](a.md)", []),
        (r"[a\](a.md) [b](b.md)", ["1: b.md"]),
        # A backslash at the end of a line is a hard line break, not an escape.
        ("[a\\\nb](b.md)", ["2: b.md"]),
    ],
)
def test_an_escaped_bracket_does_not_end_the_link_text(tmp_path, capsys, text, links):
    page = tmp_path / "page.md"
    page.write_text(text, encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:{link}\n" for link in links)


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        (r"[a](my\_file.md)", ["my_file.md"]),
        (r"[a](b\(c\).md)", ["b(c).md"]),
        (r'[a](b\(c\).md "T\"t") [d](d.md)', ["b(c).md", "d.md"]),
        # Before any other character a backslash is a part of the address.
        (r"[a](docs\guide.md)", [r"docs\guide.md"]),
        # Read once, from left to right: the backslash that is kept escapes nothing.
        (r"[a](a\\b.md)", [r"a\b.md"]),
        (r"[a](a\\\_b.md)", [r"a\_b.md"]),
        # An escaped `)` does not close the link; one after an escaped backslash does.
        (r"[a](b\)", []),
        (r"[a](b\) [c](c.md)", ["c.md"]),
        (r"[a](b\\) [c](c.md)", ["b\\", "c.md"]),
    ],
)
def test_a_backslash_escapes_punctuation_in_the_address(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        (
            "[w](https://en.wikipedia.org/wiki/Python_(programming_language))",
            ["https://en.wikipedia.org/wiki/Python_(programming_language)"],
        ),
        ("(see [a](b.md))", ["b.md"]),
        ("[a](a_(b_(c_(d))).md)", ["a_(b_(c_(d))).md"]),
        ('[a](a_(b).md "T")', ["a_(b).md"]),
        ("[a](b.md (B))", ["b.md"]),
        # An unclosed `(` makes no link.
        ("[a](b(c.md)", []),
        ("[a](b(c.md) [d](d.md)", ["d.md"]),
        # An escaped parenthesis does not count for the balance.
        (r"[a](b\(c.md) [d](d.md)", ["b(c.md", "d.md"]),
        (r"[a](b(c\).md) [d](d.md)", ["d.md"]),
        (r"[a](b(c\)d).md) [d](d.md)", ["b(c)d).md", "d.md"]),
        # A `<!--` in the title of a link with such an address starts no comment.
        (
            '[x](x_(1).md "<!--") [a](a.md) <!-- c --> [b](b.md)',
            ["x_(1).md", "a.md", "b.md"],
        ),
        # A comment that starts inside the parentheses is still a comment.
        ('[x](x_(<!--).md "t") --> [b](b.md)', ["b.md"]),
    ],
)
def test_balanced_parentheses_are_part_of_the_address(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        ("[a](<my file.md>)", ["my file.md"]),
        ("[a](<b.md>)", ["b.md"]),
        ('[a](<my file.md> "Title")', ["my file.md"]),
        ("[a]( <my file.md> )", ["my file.md"]),
        ('[a]( <my file.md> "Title" )', ["my file.md"]),
        ("[a](<b (c).md>)", ["b (c).md"]),
        ("[a](<b).md>) [d](d.md)", ["b).md", "d.md"]),
        (r"[a](<b\>c.md>)", ["b>c.md"]),
        (r"[a](<b\<c.md>)", ["b<c.md"]),
        # The first backslash escapes the second one, not the `>`.
        (r"[a](<b\\>) [d](d.md)", ["b\\", "d.md"]),
        # Never read as a plain address: not closed on its line, empty, or with text after it.
        ("[a](<b.md)", []),
        (r"[a](<b.md\>)", []),
        ("[a](<b\nc.md>)", []),
        ("[a](<>)", []),
        ("[a](<b.md>c)", []),
        # As in Markdown, no unescaped `<` in it: the first bracket does not run into the next link.
        ("[a](<b.md) [c](<c.md>)", ["c.md"]),
        # An escaped `<` starts a plain address.
        (r"[a](\<b.md)", ["<b.md"]),
        # A comment before the address is not an address in brackets.
        ("[x](<!-- c --> x.md)", ["x.md"]),
        ("[x](<!-- c --> <my file.md>)", ["my file.md"]),
        # A `<!--` in the title starts no comment.
        ('[x](<my file.md> "<!--") [a](a.md) <!-- c -->', ["my file.md", "a.md"]),
        ('[x](<> "<!--") [a](a.md) <!-- c -->', ["a.md"]),
    ],
)
def test_an_address_can_stand_in_angle_brackets(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)


@pytest.mark.parametrize(
    "address",
    [
        "https://example.com/a",
        "http://example.com/b",
        "HTTPS://example.com/a",
        "HTTP://example.com/b",
    ],
)
def test_a_bare_web_address_is_listed_and_counted(tmp_path, capsys, address):
    page = tmp_path / "page.md"
    page.write_text(f"# Links\n\nSee <{address}>.\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0
    assert capsys.readouterr().out == f"{page}:3: {address}\n"

    assert main(["--count", str(page)]) == 0
    assert capsys.readouterr().out == f"{page}: 1\n"


@pytest.mark.parametrize(
    "text",
    [
        "<br>",
        '<a name="x">',
        '<a href="https://example.com">',
        "<me@example.com>",
        "<https://example.com/a b>",
        "<https://example.com/a\nb>",
        "<https://>",
        "<https://example.com/a",
        "<ftp://example.com/a>",
        "https://example.com/a",
    ],
)
def test_what_is_not_a_web_address_in_angle_brackets_is_not_listed(tmp_path, capsys, text):
    page = tmp_path / "page.md"
    page.write_text(f"<https://example.com/1>\n{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: https://example.com/1\n"


def test_bare_addresses_and_other_links_are_listed_in_the_order_of_the_file(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text(
        "[a](a.md) <https://example.com/1> [b](b.md)\n"
        "<https://example.com/2><https://example.com/3> [c][id]\n"
        "\n"
        "[id]: c.md\n"
        "\n"
        "<https://example.com/4>\n",
        encoding="utf-8",
    )

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == (
        f"{page}:1: a.md\n"
        f"{page}:1: https://example.com/1\n"
        f"{page}:1: b.md\n"
        f"{page}:2: https://example.com/2\n"
        f"{page}:2: https://example.com/3\n"
        f"{page}:2: c.md\n"
        f"{page}:6: https://example.com/4\n"
    )


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("[<https://example.com/a>](b.md)", "b.md"),
        ("[a](<https://example.com/a>)", "https://example.com/a"),
        ('[a](b.md "<https://example.com/a>")', "b.md"),
        # The same in a reference-style link, but only when its id has a definition.
        ("[<https://example.com/a>][id]\n\n[id]: b.md", "b.md"),
        ("[<https://example.com/a>][id]", "https://example.com/a"),
        ("[<https://example.com/a>]", "https://example.com/a"),
        ('[a][id]\n\n[id]: b.md "<https://example.com/a>"', "b.md"),
        # The address of a definition is listed where the id is used, not as a bare address too.
        ("[a][id]\n\n[id]: <https://example.com/a>", "https://example.com/a"),
        # The bare address starts first: the brackets in it are a part of it.
        ("<https://example.com/[id]>\n\n[id]: b.md", "https://example.com/[id]"),
    ],
)
def test_a_bare_address_that_overlaps_a_link_gives_one_link(tmp_path, capsys, text, target):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {target}\n"


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        ("<!-- <https://example.com/a> -->", []),
        (r"\<https://example.com/a>", []),
        (r"\\<https://example.com/a>", ["https://example.com/a"]),
        (r"\\\<https://example.com/a>", []),
        # No backslash escapes inside the brackets.
        (r"<https://example.com/a\_b>", [r"https://example.com/a\_b"]),
        ("<https://example.com/a\\>", ["https://example.com/a\\"]),
    ],
)
def test_comments_and_backslashes_around_and_in_a_bare_address(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text} [b](b.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(
        f"{page}:1: {target}\n" for target in [*targets, "b.md"]
    )


@pytest.mark.parametrize(
    ("written", "target"),
    [
        ("https://example.com/?a=1&amp;b=2", "https://example.com/?a=1&b=2"),
        ("https://example.com/?a=1&#38;b=2", "https://example.com/?a=1&b=2"),
        ("https://example.com/?a=1&#x26;b=2", "https://example.com/?a=1&b=2"),
        # Decoded once.
        ("https://example.com/?a=1&amp;amp;b=2", "https://example.com/?a=1&amp;b=2"),
        # Decoded after the address is found: the character does not end it.
        ("https://example.com/a&gt;b", "https://example.com/a>b"),
        # A backslash is kept, and does not escape the reference after it.
        (r"https://example.com/a\_b?a=1\&amp;b=2", r"https://example.com/a\_b?a=1\&b=2"),
    ],
)
def test_a_character_reference_in_a_bare_address_is_decoded(tmp_path, capsys, written, target):
    page = tmp_path / "page.md"
    page.write_text(f"<{written}> [b](b.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {target}\n{page}:1: b.md\n"


@pytest.mark.parametrize(
    "address",
    [
        r"https://example.com/a\_b\\c",
        # Without the closing `;` it is not a reference.
        "https://example.com/?a=1&copy=2",
        "https://example.com/a&nosuch;b",
        # A line break or another control character would break up the output.
        "https://example.com/a&#10;b",
        "https://example.com/a&#xD;b",
        "https://example.com/a&Tab;b",
        "https://example.com/a&#0;b",
        "https://example.com/a&#x2028;b",
    ],
)
def test_a_backslash_or_an_undecoded_reference_in_a_bare_address_is_kept(tmp_path, capsys, address):
    page = tmp_path / "page.md"
    page.write_text(f"<{address}>\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {address}\n"


@pytest.mark.parametrize("mark", string.punctuation)
def test_each_punctuation_mark_can_be_escaped_in_the_address(tmp_path, capsys, mark):
    page = tmp_path / "page.md"
    page.write_text(f"[a](a\\{mark}b.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: a{mark}b.md\n"


@pytest.mark.parametrize(
    ("written", "target"),
    [
        ("https://example.com/?x=1&amp;y=2", "https://example.com/?x=1&y=2"),
        ("https://example.com/?x=1&#38;y=2", "https://example.com/?x=1&y=2"),
        ("https://example.com/?x=1&#x26;y=2", "https://example.com/?x=1&y=2"),
        ("https://example.com/?x=1&#X26;y=2", "https://example.com/?x=1&y=2"),
        ("caf&eacute;.md", "café.md"),
        # Decoded once.
        ("a&amp;amp;b.md", "a&amp;b.md"),
        ("a&#38;#38;b.md", "a&#38;b.md"),
        # Decoded after the link is found: the character does not end the link.
        ("x&#41;y.md", "x)y.md"),
        ("x&#32;y.md", "x y.md"),
        # A decoded backslash escapes nothing.
        ("a&#92;_b.md", r"a\_b.md"),
        # The first backslash escapes the second one, not the `&`.
        (r"a\\&amp;b.md", r"a\&b.md"),
    ],
)
def test_a_character_reference_in_the_address_is_decoded(tmp_path, capsys, written, target):
    page = tmp_path / "page.md"
    page.write_text(f"[a]({written}) [b](b.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {target}\n{page}:1: b.md\n"


@pytest.mark.parametrize(
    "target",
    [
        # Without the closing `;` it is not a reference.
        "https://example.com/?x=1&copy=2",
        "https://example.com/?x=1&#38",
        "https://example.com/?x=1%26y=2",
        "a&nosuch;b.md",
        # A line break or another control character would break up the output.
        "a&#10;b.md",
        "a&#xD;b.md",
        "a&NewLine;b.md",
        "a&Tab;b.md",
        "a&#0;b.md",
        "a&#x85;b.md",
        "a&#x2028;b.md",
        "a&#x2029;b.md",
        # No character has these numbers: a surrogate, and two that are too high.
        "a&#xD800;b.md",
        "a&#x110000;b.md",
        "a&#9999999;b.md",
    ],
)
def test_what_is_not_a_reference_to_a_printable_character_is_kept(tmp_path, capsys, target):
    page = tmp_path / "page.md"
    page.write_text(f"[a]({target})\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {target}\n"


@pytest.mark.parametrize(
    ("written", "target"),
    [
        (r"a\&amp;b.md", "a&amp;b.md"),
        (r"a&\#38;b.md", "a&#38;b.md"),
    ],
)
def test_an_escaped_character_reference_is_not_decoded(tmp_path, capsys, written, target):
    page = tmp_path / "page.md"
    page.write_text(f"[a]({written})\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {target}\n"


@pytest.mark.parametrize(
    ("text", "links"),
    [
        ("[one](1.md) <!-- [old](old.md) --> [two](2.md)", ["1: 1.md", "1: 2.md"]),
        (
            "[one](1.md)\n<!--\n[old](old.md)\n[older](older.md)\n-->\n[two](2.md)",
            ["1: 1.md", "6: 2.md"],
        ),
        (
            "[one](1.md) <!-- [x](x.md) --> [two](2.md)\n<!-- [y](y.md)\n--> [three](3.md)",
            ["1: 1.md", "1: 2.md", "3: 3.md"],
        ),
        ("[text]<!-- not a link -->(a.md) [b](b.md)", ["1: b.md"]),
        (r"\<!-- [shown](a.md) --> [b](b.md)", ["1: a.md", "1: b.md"]),
        ("[one](1.md) <!-- [two](2.md)", ["1: 1.md", "1: 2.md"]),
        # `<!-->` and `<!--->` are whole comments, with nothing in them.
        ("<!--> [a](a.md) <!-- [x](x.md) --> [b](b.md)", ["1: a.md", "1: b.md"]),
        ("<!---> [a](a.md) <!-- [x](x.md) --> [b](b.md)", ["1: a.md", "1: b.md"]),
        ("<!-->\n[a](a.md)\n<!--\n[x](x.md)\n-->\n[b](b.md)", ["2: a.md", "6: b.md"]),
        ("<!----> [a](a.md) <!-- [x](x.md) --> [b](b.md)", ["1: a.md", "1: b.md"]),
    ],
)
def test_links_in_html_comments_are_not_listed(tmp_path, capsys, text, links):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:{link}\n" for link in links)


@pytest.mark.parametrize(
    ("text", "links"),
    [
        (
            '[x](x.md "<!--") [a](a.md) <!-- [old](old.md) --> [b](b.md)',
            ["1: x.md", "1: a.md", "1: b.md"],
        ),
        (
            "[x](x.md '<!--') [a](a.md) <!-- [old](old.md) --> [b](b.md)",
            ["1: x.md", "1: a.md", "1: b.md"],
        ),
        (
            "[x](x.md (<!--)) [a](a.md) <!-- [old](old.md) --> [b](b.md)",
            ["1: x.md", "1: a.md", "1: b.md"],
        ),
        ('[x](x.md "<!--") [y](y.md "-->")', ["1: x.md", "1: y.md"]),
        ('[x](x.md "<!--")\n[a](a.md)\n<!-- note -->', ["1: x.md", "2: a.md"]),
        # The escaped `)` does not end the address, so the title is still a title.
        (r'[x](x\).md "<!--") [a](a.md) <!-- c -->', ["1: x).md", "1: a.md"]),
        # Real comments in the link itself, before and after its title.
        ('[x <!-- ] --> y](x.md "<!--") [a](a.md) <!-- c -->', ["1: x.md", "1: a.md"]),
        ('[x](<!-- c --> x.md <!-- c --> "<!--" <!-- c -->) [a](a.md)', ["1: x.md", "1: a.md"]),
    ],
)
def test_a_comment_opener_in_a_link_title_is_title_text(tmp_path, capsys, text, links):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:{link}\n" for link in links)


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        # The link is itself in a comment.
        ('<!-- [x](x.md "<!--") --> [a](a.md)', ["a.md"]),
        # The comment starts in the link text, before any title.
        ('[one <!-- ](no.md "t") --> two](b.md)', ["b.md"]),
        # The escaped bracket means there is no link, so there is no title.
        (r'\[x](x.md "<!--") [a](a.md) <!-- c --> [b](b.md)', ["b.md"]),
    ],
)
def test_a_comment_opener_outside_a_link_title_starts_a_comment(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)


def test_a_link_is_printed_with_its_line(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("\n" * 11 + "[b](b.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0
    assert capsys.readouterr().out == f"{page}:12: b.md\n"
    assert main([str(page)]) == 1
    assert capsys.readouterr().out == f"{page}:12: b.md: file not found\n"


def test_links_to_the_same_address_have_their_own_lines(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("# Page\n\n[b](b.md)\n\nText\n[again](b.md)\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:3: b.md\n{page}:6: b.md\n"


@pytest.mark.parametrize(
    ("text", "links"),
    [
        # A comment on its own, on lines 1 to 3.
        ("<!--\nnote\n-->\n[b](b.md)", ["4: b.md"]),
        (
            "<!-- one\n--> [a](a.md) <!--\n\n--> [b](b.md)\n[c](c.md)",
            ["2: a.md", "4: b.md", "5: c.md"],
        ),
        # The line of a link is the one on which its address starts.
        ("[a\nb](b.md)\n[c](c.md)", ["2: b.md", "3: c.md"]),
        ("[a](\nb.md\n)\n[c](c.md)", ["2: b.md", "4: c.md"]),
        # A comment in a link without a title, and in links with one: before and after the address.
        ("[a <!--\n\n--> b](b.md) [c](c.md)", ["3: b.md", "3: c.md"]),
        ('[a <!--\n\n--> b](b.md "T")\n[c](c.md)', ["3: b.md", "4: c.md"]),
        ('[a](<!--\n--> b.md <!--\n\n--> "T")\n[c](c.md)', ["2: b.md", "5: c.md"]),
        ('[a](b.md "T" <!--\n-->)\n[c](c.md)', ["1: b.md", "3: c.md"]),
        # A title over two lines, with a `<!--` that starts no comment.
        ('[a](b.md "<!--\n-->")\n[c](c.md)', ["1: b.md", "3: c.md"]),
    ],
)
def test_the_line_is_right_when_links_and_comments_span_lines(tmp_path, capsys, text, links):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:{link}\n" for link in links)


@pytest.mark.parametrize(
    "use",
    [
        "[text][guide]",
        "[guide][]",
        "[guide]",
        "[text][GUIDE]",
        "[Guide][]",
        "[gUIDe]",
        "![alt][guide]",
        "![guide]",
        # Spaces around the id do not count.
        "[text][ guide ]",
        "[ guide ][]",
        "[ guide ]",
        # The parentheses hold no address, so this is no inline link.
        "[guide](not a link)",
        # Brackets in the text.
        r"[a \[b\] c][guide]",
        "[a [b] c][guide]",
    ],
)
@pytest.mark.parametrize("defined_first", [True, False])
def test_a_reference_gives_the_address_of_its_definition(tmp_path, capsys, use, defined_first):
    page = tmp_path / "page.md"
    text = f"[guide]: b.md\n{use}\n" if defined_first else f"{use}\n\n[guide]: b.md\n"
    page.write_text(text, encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:{2 if defined_first else 1}: b.md\n"


@pytest.mark.parametrize(
    ("use", "defined"),
    [
        ("[the  user\nguide]", "The User Guide"),
        ("[text][the user   guide]", " the  user guide "),
        # `casefold`, not `lower`.
        ("[STRASSE]", "straße"),
        (r"[a\]b]", r"a\]b"),
    ],
)
def test_an_id_is_compared_without_case_and_extra_spaces(tmp_path, capsys, use, defined):
    page = tmp_path / "page.md"
    page.write_text(f"{use}\n\n[{defined}]: b.md\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: b.md\n"


def test_references_and_inline_links_come_in_text_order(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text(
        "See [the guide][Guide], [a](a.md), [guide][] and [GUIDE]. This [word] is plain text.\n"
        '\n[guide]: b.md "Title"\n',
        encoding="utf-8",
    )

    assert main(["--list", str(page)]) == 0
    targets = ["b.md", "a.md", "b.md", "b.md"]
    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)
    assert main(["--count", str(page)]) == 0
    assert capsys.readouterr().out == f"{page}: 4\n"


def test_a_reference_has_the_line_of_its_use(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text(
        "[b]: b.md\n[b]\n\n[a](a.md)\n[b][]\n[two\nlines][b] [c](c.md)\n", encoding="utf-8"
    )

    assert main(["--list", str(page)]) == 0

    links = ["2: b.md", "4: a.md", "5: b.md", "7: b.md", "7: c.md"]
    assert capsys.readouterr().out == "".join(f"{page}:{link}\n" for link in links)


@pytest.mark.parametrize(
    ("definition", "target"),
    [
        ('[id]: b.md "Title"', "b.md"),
        ("[id]: b.md 'Title'", "b.md"),
        ("[id]: b.md (Title)", "b.md"),
        (r'[id]: b.md "a \"b\" [c]"  ', "b.md"),
        ("[id]:b.md", "b.md"),
        ("   [id]:   b.md", "b.md"),
        (
            "[id]: https://en.wikipedia.org/wiki/Python_(language)",
            "https://en.wikipedia.org/wiki/Python_(language)",
        ),
        ('[id]: a_(b).md "Title"', "a_(b).md"),
        ("[id]: a)b(.md", "a)b(.md"),
        (r"[id]: my\_file.md", "my_file.md"),
        ("[id]: https://example.com/?x=1&amp;y=2", "https://example.com/?x=1&y=2"),
    ],
)
def test_a_definition_gives_its_address_only(tmp_path, capsys, definition, target):
    page = tmp_path / "page.md"
    page.write_text(f"[text][id]\n\n{definition}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: {target}\n"


@pytest.mark.parametrize("use", ["[text][id]", "[id][]", "[id]"])
def test_a_definition_can_have_its_address_in_angle_brackets(tmp_path, capsys, use):
    page = tmp_path / "page.md"
    page.write_text(f"[id]: <my file.md>\n\nSee {use}.\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:3: my file.md\n"


@pytest.mark.parametrize("title", ['"title"', "'title'", "(title)"])
def test_a_title_after_an_address_in_angle_brackets_is_not_listed(tmp_path, capsys, title):
    page = tmp_path / "page.md"
    page.write_text(f"[text][id]\n\n[id]: <my file.md> {title}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: my file.md\n"


def test_a_definition_in_angle_brackets_is_read_as_in_an_inline_link(tmp_path, capsys):
    address = r"<a\>b&amp;c.md>"
    page = tmp_path / "page.md"
    page.write_text(f"[x]({address})\n[id]\n\n[id]: {address}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:1: a>b&c.md\n{page}:2: a>b&c.md\n"


@pytest.mark.parametrize(
    "text",
    [
        # No definition.
        "[text]",
        "[text][id]",
        "[text][]",
        "- [ ] task",
        # The text has a definition, but the id has none.
        "[text][id]\n\n[text]: b.md",
        # Footnotes.
        "Text[^1]\n\n[^1]: text",
        "Text[^1]\n\n[^1]: b.md",
        # Escaped brackets.
        "\\[id]\n\n[id]: b.md",
        "\\[id][]\n\n[id]: b.md",
        "[id\\]\n\n[id]: b.md",
        # Definitions that no link uses.
        "[id]: b.md",
        "[id]: b.md\n[other]: b.md",
        # Definitions and uses in comments.
        "[id]\n\n<!-- [id]: b.md -->",
        "[id]\n\n<!--\n[id]: b.md\n-->",
        "<!-- [id] [text][id] -->\n\n[id]: b.md",
        # Not definitions.
        "[id]\n\n[id]: see b.md",
        '[id]\n\n[id]: b.md "Title" more',
        '[id]\n\n[id]: b.md "Title\nmore"',
        "[id]\n\n    [id]: b.md",
        "[id]\n\ntext [id]: b.md",
        "[id]\n\n[id]:\nb.md",
        "[id]\n\n[id]: <b.md> more text",
        '[id]\n\n[id]: <b.md> "Title" more',
        '[id]\n\n[id]: <b.md>"Title"',
        "[id]\n\n[id]: <b.md>c.md",
        "[id]\n\n[id]: <b.md",
        "[id]\n\n[id]: <a<b.md>",
        "[id]\n\n[id]: <a\nb.md>",
        "[ ]\n\n[ ]: b.md",
    ],
)
def test_what_is_no_reference_to_a_definition_gives_no_link(tmp_path, capsys, text):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == ""


def test_the_first_definition_of_an_id_wins(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("[id]: first.md\n[ID]: second.md\n\n[text][id]\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}:4: first.md\n"


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        ("[id](a.md)", ["a.md"]),
        ("![id](a.png) [id]", ["a.png", "b.md"]),
        # The brackets before an inline link are plain text.
        ("[id][x](a.md)", ["a.md"]),
        ("[text][id](a.md)", ["a.md"]),
        ("[text][id][x](a.md)", ["b.md", "a.md"]),
        ("[id][][x](a.md)", ["b.md", "a.md"]),
        ('[x](a.md "[id]") [id]', ["a.md", "b.md"]),
        # Inline links are still found in a line that is a definition.
        ('[other]: c.md "[x](a.md) [id]"', ["a.md"]),
        # A footnote is no definition, so its text can have links.
        ("[^1]: [id]", ["b.md"]),
    ],
)
def test_inline_links_are_the_same_next_to_references(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n\n[id]: b.md\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}:1: {target}\n" for target in targets)


def test_help_describes_reference_style_links(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    assert "reference-style links" in " ".join(capsys.readouterr().out.split())


def test_count_prints_the_number_of_links(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("[a](a.md) [b](b.md)\n[c](c.md)\n", encoding="utf-8")

    assert main(["--count", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}: 3\n"


@pytest.mark.parametrize("text", ["", "No links here.\n", "<!-- [a](a.md) -->\n"])
def test_count_lists_a_file_without_links_as_0(tmp_path, capsys, text):
    page = tmp_path / "page.md"
    page.write_text(text, encoding="utf-8")

    assert main(["--count", str(page)]) == 0

    assert capsys.readouterr().out == f"{page}: 0\n"


def test_count_lists_files_and_standard_input_without_links_in_order(tmp_path, stdin, capsys):
    empty = tmp_path / "empty.md"
    empty.write_text("", encoding="utf-8")
    page = tmp_path / "page.md"
    page.write_text("[a](a.md)\n", encoding="utf-8")
    stdin("")

    assert main(["--count", str(empty), "-", str(page)]) == 0

    assert capsys.readouterr().out == f"{empty}: 0\n-: 0\n{page}: 1\n"


def test_a_file_without_links_prints_nothing_without_count(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("No links here.\n", encoding="utf-8")

    assert main(["--list", str(page)]) == 0

    assert capsys.readouterr().out == ""


def test_count_goes_through_the_files_in_order(tmp_path, stdin, capsys):
    first = tmp_path / "first.md"
    first.write_text("[a](a.md) [b](b.md)\n", encoding="utf-8")
    missing = tmp_path / "missing.md"
    last = tmp_path / "last.md"
    last.write_text("[c](c.md)\n", encoding="utf-8")
    stdin("[d](d.md) [e](e.md) [f](f.md)\n")

    assert main(["--count", str(first), str(missing), "-", str(last)]) == 1

    captured = capsys.readouterr()
    assert captured.out == f"{first}: 2\n-: 3\n{last}: 1\n"
    assert captured.err == f"linkcheck: {missing}: no such file\n"


def test_help_describes_count(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    assert "print how many links each file has" in " ".join(capsys.readouterr().out.split())


def test_version_prints_the_name_and_the_installed_version(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--version"])

    assert stop.value.code == 0
    assert capsys.readouterr().out == f"linkcheck {version('linkcheck')}\n"


def test_no_arguments_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as stop:
        main([])

    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("usage: linkcheck")


def test_a_missing_file_is_named_and_the_other_files_are_still_read(tmp_path, capsys):
    first = tmp_path / "first.md"
    first.write_text("[a](a.md)\n", encoding="utf-8")
    missing = tmp_path / "missing.md"
    last = tmp_path / "last.md"
    last.write_text("[b](b.md)\n", encoding="utf-8")

    assert main(["--list", str(first), str(missing), str(last)]) == 1

    captured = capsys.readouterr()
    assert captured.out == f"{first}:1: a.md\n{last}:1: b.md\n"
    assert captured.err == f"linkcheck: {missing}: no such file\n"


def test_each_missing_file_is_named_in_the_order_given(tmp_path, capsys):
    # The `/./` checks that a path is shown as given, not normalized.
    missing = [f"{tmp_path}/./z.md", f"{tmp_path}/a.md"]

    assert main(["--quiet", *missing]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "".join(f"linkcheck: {path}: no such file\n" for path in missing)


@pytest.fixture
def stdin(monkeypatch):
    """Put text on standard input as UTF-8 bytes, under a locale that is not UTF-8."""

    def put(text):
        stream = io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="ascii")
        monkeypatch.setattr("sys.stdin", stream)

    return put


def test_a_dash_reads_standard_input(stdin, capsys):
    stdin("[b](b.md)")

    assert main(["--list", "-"]) == 0

    assert capsys.readouterr().out == "-:1: b.md\n"


@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_a_link_of_standard_input_is_printed_with_its_line(stdin, capsys, line_end):
    stdin(line_end * 11 + f"[b](b.md){line_end}")

    assert main(["--list", "-"]) == 0

    assert capsys.readouterr().out == "-:12: b.md\n"


def test_a_definition_in_standard_input_can_end_in_a_windows_line_break(stdin, capsys):
    stdin('[a] [b]\r\n\r\n[a]: a.md\r\n[b]: b.md "Title"\r\n')

    assert main(["--list", "-"]) == 0

    assert capsys.readouterr().out == "-:1: a.md\n-:1: b.md\n"


def test_standard_input_is_read_as_utf_8(stdin, capsys):
    stdin("[café](café.md)\n")

    assert main(["--list", "-"]) == 0

    assert capsys.readouterr().out == "-:1: café.md\n"


def test_a_dash_after_a_file_name_is_read_after_it(tmp_path, stdin, capsys):
    page = tmp_path / "page.md"
    page.write_text("[a](a.md)\n", encoding="utf-8")
    stdin("[b](b.md)\n")

    assert main(["--list", str(page), "-"]) == 0

    assert capsys.readouterr().out == f"{page}:1: a.md\n-:1: b.md\n"


def test_a_dash_between_file_names_is_read_in_its_turn(tmp_path, stdin, capsys):
    first = tmp_path / "first.md"
    first.write_text("[a](a.md)\n", encoding="utf-8")
    last = tmp_path / "last.md"
    last.write_text("[c](c.md)\n", encoding="utf-8")
    stdin("[b](b.md)\n")

    assert main(["--list", str(first), "-", str(last)]) == 0

    assert capsys.readouterr().out == f"{first}:1: a.md\n-:1: b.md\n{last}:1: c.md\n"


def test_help_describes_the_dash(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    assert "- reads standard input" in " ".join(capsys.readouterr().out.split())


def test_stops_quietly_when_the_reader_closes_a_long_output(tmp_path):
    page = tmp_path / "page.md"
    # Far more output than a pipe holds: linkcheck is still writing when the pipe closes.
    page.write_text("".join(f"[a](missing-{i}.md)\n" for i in range(60_000)), encoding="utf-8")

    with subprocess.Popen(
        [LINKCHECK, "--list", page],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    ) as process:
        first_line = process.stdout.readline()
        process.stdout.close()
        errors = process.stderr.read()

    assert first_line == f"{page}:1: missing-0.md\n"
    assert errors == ""
    assert process.returncode == 1


@pytest.mark.parametrize("options", [[], ["--list"], ["--count"], ["--format", "json"]])
def test_stops_quietly_when_the_reader_is_gone_before_a_short_output(tmp_path, options):
    page = tmp_path / "page.md"
    page.write_text("[a](a.md)\n", encoding="utf-8")
    read_end, write_end = os.pipe()
    os.close(read_end)

    # The one line stays in Python's buffer until the end, so only the last flush can fail.
    try:
        result = subprocess.run(
            [LINKCHECK, *options, page], stdout=write_end, stderr=subprocess.PIPE, encoding="utf-8"
        )
    finally:
        os.close(write_end)

    assert result.stderr == ""
    assert result.returncode == 1


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_no_broken_link_is_exit_code_0_when_the_reader_is_gone(tmp_path, output_format):
    page = tmp_path / "page.md"
    page.write_text("[a](page.md)\n", encoding="utf-8")
    read_end, write_end = os.pipe()
    os.close(read_end)

    try:
        result = subprocess.run(
            [LINKCHECK, "--quiet", "--format", output_format, page],
            stdout=write_end,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
    finally:
        os.close(write_end)

    assert result.stderr == ""
    assert result.returncode == 0


@pytest.mark.parametrize(
    "names",
    [
        ["one.md", "missing.md"],
        ["missing.md", "one.md", "two.md"],
        ["one.md", "missing.md", "two.md", "missing-too.md"],
    ],
)
def test_all_links_are_listed_when_only_the_reader_of_stderr_is_gone(tmp_path, names):
    (tmp_path / "one.md").write_text("[a](a.md)\n", encoding="utf-8")
    (tmp_path / "two.md").write_text("[b](b.md)\n", encoding="utf-8")
    lines = {"one.md": "one.md:1: a.md\n", "two.md": "two.md:1: b.md\n"}
    read_end, write_end = os.pipe()
    os.close(read_end)

    try:
        result = subprocess.run(
            [LINKCHECK, "--list", *names],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=write_end,
            encoding="utf-8",
        )
    finally:
        os.close(write_end)

    assert result.stdout == "".join(lines.get(name, "") for name in names)
    assert result.returncode == 1


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The current folder of the test, empty at the start."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_a_link_to_a_missing_file_is_reported(folder, capsys):
    (folder / "page.md").write_text("[a](docs/missing.md)\n", encoding="utf-8")

    assert main(["page.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == "page.md:1: docs/missing.md: file not found\n"
    assert captured.err == "1 link checked, 1 broken\n"


def test_only_broken_links_are_reported_each_time_they_appear(folder, capsys):
    (folder / "b.md").write_text("", encoding="utf-8")
    (folder / "page.md").write_text("[x](x.md) [b](b.md) [y](y.md)\n[x](x.md)\n", encoding="utf-8")

    assert main(["page.md"]) == 1

    assert capsys.readouterr().out == (
        "page.md:1: x.md: file not found\n"
        "page.md:1: y.md: file not found\n"
        "page.md:2: x.md: file not found\n"
    )


def test_a_broken_reference_is_reported_for_each_use(folder, capsys):
    (folder / "b.md").write_text("", encoding="utf-8")
    text = "[b] [text][x]\n[x]\n\n[b]: b.md\n[x]: x.md\n"
    (folder / "page.md").write_text(text, encoding="utf-8")

    assert main(["page.md"]) == 1

    assert capsys.readouterr().out == (
        "page.md:1: x.md: file not found\npage.md:2: x.md: file not found\n"
    )


@pytest.mark.parametrize("target", ["docs/b.md", "./docs/b.md", "docs", "docs/", "docs/../docs"])
def test_a_link_to_an_existing_file_or_folder_prints_nothing(folder, capsys, target):
    (folder / "docs").mkdir()
    (folder / "docs" / "b.md").write_text("", encoding="utf-8")
    (folder / "page.md").write_text(f"[a]({target})\n", encoding="utf-8")

    assert main(["page.md"]) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "1 link checked, 0 broken\n"


@pytest.mark.parametrize("absolute", [False, True])
def test_links_are_looked_up_from_the_folder_of_the_markdown_file(folder, capsys, absolute):
    (folder / "docs").mkdir()
    (folder / "docs" / "beside.md").write_text("", encoding="utf-8")
    (folder / "current.md").write_text("", encoding="utf-8")
    text = "[a](beside.md) [b](current.md) [c](../current.md)\n"
    (folder / "docs" / "page.md").write_text(text, encoding="utf-8")
    name = str(folder / "docs" / "page.md") if absolute else "docs/page.md"

    assert main([name]) == 1

    assert capsys.readouterr().out == f"{name}:1: current.md: file not found\n"


def test_links_of_standard_input_are_looked_up_from_the_current_folder(folder, stdin, capsys):
    (folder / "docs").mkdir()
    (folder / "docs" / "b.md").write_text("", encoding="utf-8")
    stdin("[a](docs/b.md) [b](b.md)\n")

    assert main(["-"]) == 1

    assert capsys.readouterr().out == "-:1: b.md: file not found\n"


@pytest.mark.parametrize("exists", [True, False])
@pytest.mark.parametrize(
    ("target", "file"),
    [
        ("docs/my%20file.md", "docs/my file.md"),
        ("docs/caf%C3%A9.md", "docs/café.md"),
        ("docs/b.md#heading", "docs/b.md"),
        ("docs/b.md?query", "docs/b.md"),
        ("docs/b.md?query#heading", "docs/b.md"),
        ("docs/b.md#heading?query", "docs/b.md"),
        # Cut first, then decode: an escaped `#` or `?` is a part of the file name.
        ("docs/a%23b.md", "docs/a#b.md"),
        ("docs/a%3Fb.md#heading", "docs/a?b.md"),
        # Decoded once only.
        ("docs/a%2520b.md", "docs/a%20b.md"),
        # An escaped `/` at the start does not make it a path from the root.
        ("%2Fdocs/b.md", "docs/b.md"),
    ],
)
def test_an_address_is_cut_and_decoded_for_the_lookup(folder, capsys, target, file, exists):
    (folder / "docs").mkdir()
    if exists:
        text = '# heading\n\n<a id="heading?query"></a>\n'
        (folder / file).write_text(text, encoding="utf-8")
    (folder / "page.md").write_text(f"[a]({target})\n", encoding="utf-8")

    assert main(["page.md"]) == (0 if exists else 1)

    # The address is shown as it is written.
    expected = "" if exists else f"page.md:1: {target}: file not found\n"
    assert capsys.readouterr().out == expected


@pytest.mark.parametrize(
    "target",
    [
        "mailto:a@example.com",
        "x-a.b+1:c",
        "#heading",
        "?query",
        "?query#heading",
        "/missing.md",
        "//example.com/a",
    ],
)
def test_links_that_are_not_relative_paths_are_not_reported(folder, capsys, target):
    (folder / "page.md").write_text(f"# heading\n\n[a]({target})\n", encoding="utf-8")

    assert main(["--quiet", "page.md"]) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize("target", ["1a:b.md", "docs/a:b.md", "b.md#a:b"])
def test_a_colon_without_a_scheme_before_it_is_part_of_a_path(folder, capsys, target):
    (folder / "page.md").write_text(f"[a]({target})\n", encoding="utf-8")

    assert main(["page.md"]) == 1

    assert capsys.readouterr().out == f"page.md:1: {target}: file not found\n"


@pytest.mark.parametrize("target", ["a%00b.md", "a" * 5000, "a%FFb.md"])
def test_an_address_that_cannot_be_a_file_name_is_not_found(folder, capsys, target):
    (folder / "page.md").write_text(f"[a]({target}) [b](b.md)\n", encoding="utf-8")

    assert main(["page.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == f"page.md:1: {target}: file not found\npage.md:1: b.md: file not found\n"
    assert captured.err == "2 links checked, 2 broken\n"


def test_a_missing_input_file_does_not_stop_the_check_of_the_others(folder, capsys):
    (folder / "first.md").write_text("[a](a.md)\n", encoding="utf-8")
    (folder / "last.md").write_text("[b](b.md)\n", encoding="utf-8")

    assert main(["--quiet", "first.md", "missing.md", "last.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == "first.md:1: a.md: file not found\nlast.md:1: b.md: file not found\n"
    assert captured.err == "linkcheck: missing.md: no such file\n"


@pytest.mark.parametrize("names", [["missing.md", "good.md"], ["broken.md", "good.md"]])
def test_a_good_file_after_a_failure_does_not_reset_the_exit_code(folder, names):
    (folder / "broken.md").write_text("[a](a.md)\n", encoding="utf-8")
    (folder / "good.md").write_text("[a](good.md)\n", encoding="utf-8")

    assert main(names) == 1


def test_list_and_count_together_are_a_usage_error(folder, capsys):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    with pytest.raises(SystemExit) as stop:
        main(["--list", "--count", "page.md"])

    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not allowed with argument" in captured.err


def test_help_describes_the_check_and_list(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "report the relative links in markdown files" in text
    assert "print every link and check none" in text


@pytest.fixture
def no_web_check(monkeypatch):
    """Make the check of a web link fail the test."""

    def fail(link, timeout):
        pytest.fail(f"{link} was checked")

    monkeypatch.setattr("linkcheck.cli.web_problem", fail)


def test_an_ignored_link_is_not_checked_and_other_links_are(folder, no_web_check, capsys):
    text = "[a](https://internal.example.com/wiki/a) [b](b.md)\n"
    (folder / "page.md").write_text(text, encoding="utf-8")

    assert main(["--ignore", "https://internal.example.com/*", "page.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == "page.md:1: b.md: file not found\n"
    assert captured.err == "1 link checked, 1 broken\n"


def test_a_link_that_matches_any_of_the_ignore_patterns_is_skipped(folder, capsys):
    (folder / "page.md").write_text("[a](docs/a.md) [b](b.md) [c](c.md)\n", encoding="utf-8")

    assert main(["--ignore", "docs/*", "--ignore", "b.md", "page.md"]) == 1

    assert capsys.readouterr().out == "page.md:1: c.md: file not found\n"


def test_ignored_broken_links_do_not_affect_the_exit_code(folder, capsys):
    (folder / "page.md").write_text("[a](docs/a.md) [b](docs/b.md)\n", encoding="utf-8")

    assert main(["page.md"]) == 1
    assert capsys.readouterr().out == (
        "page.md:1: docs/a.md: file not found\npage.md:1: docs/b.md: file not found\n"
    )

    assert main(["--ignore", "docs/*", "page.md"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("pattern", "target", "ignored"),
    [
        # The whole address, with the `#...` part.
        ("docs/a.md", "docs/a.md", True),
        ("docs", "docs/a.md", False),
        ("a.md", "docs/a.md", False),
        ("a.md", "a.md#part", False),
        ("a.md#*", "a.md#part", True),
        # `*` is any text, also none and with `/` in it.
        ("docs/*", "docs/a/b.md", True),
        ("docs/*", "docs/", True),
        ("docs/*", "other/docs/a.md", False),
        ("*/a.md", "docs/more/a.md", True),
        ("*/a.md", "a.md", False),
        ("docs/*/a*.md", "docs/x/y/a.md", True),
        ("docs/*/a*.md", "docs/a.md", False),
        ("*", "docs/a.md", True),
        # Every other character is itself.
        ("a.md?x=*", "a.md?x=1", True),
        ("a?.md", "ab.md", False),
        ("a[bc].md", "a[bc].md", True),
        ("a[bc].md", "ab.md", False),
        ("a.md", "a-md", False),
        ("Docs/*", "docs/a.md", False),
        # The address as it is written, not the path that it stands for.
        ("my%20file.md", "my%20file.md", True),
        ("my file.md", "my%20file.md", False),
    ],
)
def test_an_ignore_pattern_matches_the_whole_address(folder, capsys, pattern, target, ignored):
    (folder / "page.md").write_text(f"[a]({target})\n", encoding="utf-8")

    # `--list` prints each link that is not ignored, whether it is broken or not.
    assert main(["--list", "--ignore", pattern, "page.md"]) == 0

    assert capsys.readouterr().out == ("" if ignored else f"page.md:1: {target}\n")


def test_count_is_the_same_with_ignore(folder, capsys):
    (folder / "page.md").write_text("[a](docs/a.md) [b](b.md)\n", encoding="utf-8")

    assert main(["--count", "page.md"]) == 0
    without_ignore = capsys.readouterr().out
    assert main(["--count", "--ignore", "docs/*", "page.md"]) == 0

    assert capsys.readouterr().out == without_ignore == "page.md: 2\n"


def test_ignore_does_not_apply_to_the_files_to_read(folder, capsys):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert main(["--quiet", "--ignore", "*", "page.md", "missing.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "linkcheck: missing.md: no such file\n"


def test_help_describes_ignore(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "--ignore PATTERN skip links whose whole address matches the pattern" in text
    assert "* stands for any text" in text
    assert "can be repeated" in text


def write_pages(folder, *names):
    """Write files with one link each, to an address made from the name of the file."""
    for name in names:
        page = folder / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"[a](to-{page.name})\n", encoding="utf-8")


def listed(*names):
    """What `--list` prints for files of `write_pages`."""
    return "".join(f"{name}:1: to-{Path(name).name}\n" for name in names)


def test_a_folder_is_read_at_any_depth_in_sorted_order(folder, capsys):
    write_pages(
        folder,
        "docs/b.md",
        "docs/a.md",
        "docs/a-b.markdown",
        "docs/a/z.md",
        "docs/a/deep/er/c.markdown",
        "docs/.draft.md",
        # A folder can have the name of a markdown file.
        "docs/c.md/d.md",
        # Not read: another ending, or not in lower case.
        "docs/notes.txt",
        "docs/a/page.mdx",
        "docs/a/UPPER.MD",
        "docs/a/md",
        "docs/a/b.md.bak",
        "outside.md",
    )

    assert main(["--list", "docs"]) == 0

    captured = capsys.readouterr()
    # Sorted as paths: `a/z.md` comes before `a-b.markdown`, unlike in a sort of the text.
    assert captured.out == listed(
        "docs/.draft.md",
        "docs/a/deep/er/c.markdown",
        "docs/a/z.md",
        "docs/a-b.markdown",
        "docs/a.md",
        "docs/b.md",
        "docs/c.md/d.md",
    )
    assert captured.err == ""


def test_links_in_a_folder_are_looked_up_from_the_folder_of_their_file(folder, capsys):
    (folder / "docs" / "guide").mkdir(parents=True)
    (folder / "docs" / "top.md").write_text("[a](guide/a.md)\n", encoding="utf-8")
    (folder / "docs" / "guide" / "a.md").write_text("[t](../top.md) [b](b.md)\n", encoding="utf-8")

    assert main(["docs"]) == 1

    assert capsys.readouterr().out == "docs/guide/a.md:1: b.md: file not found\n"


def test_count_prints_a_line_for_each_file_of_a_folder(folder, capsys):
    write_pages(folder, "docs/a.md", "docs/guide/b.md")
    (folder / "docs" / "empty.md").write_text("", encoding="utf-8")

    assert main(["--count", "docs"]) == 0

    assert capsys.readouterr().out == "docs/a.md: 1\ndocs/empty.md: 0\ndocs/guide/b.md: 1\n"


def test_dot_folders_and_node_modules_in_a_folder_are_skipped(folder, capsys):
    write_pages(
        folder,
        "docs/.hidden/a.md",
        "docs/.hidden/deep/a.md",
        "docs/guide/.hidden/a.md",
        "docs/node_modules/a.md",
        "docs/guide/node_modules/package/a.md",
        "docs/guide/b.md",
        "docs/my_node_modules/c.md",
    )

    assert main(["--list", "docs"]) == 0

    assert capsys.readouterr().out == listed("docs/guide/b.md", "docs/my_node_modules/c.md")


@pytest.mark.parametrize("name", [".github", "node_modules", "docs/.hidden"])
def test_a_folder_that_is_skipped_below_another_is_read_when_named(folder, capsys, name):
    write_pages(folder, f"{name}/a.md", f"{name}/deep/b.md", f"{name}/.hidden/c.md")

    assert main(["--list", name]) == 0

    assert capsys.readouterr().out == listed(f"{name}/a.md", f"{name}/deep/b.md")


@pytest.mark.parametrize(
    ("current", "name", "shown"),
    [
        (".", ".", ["a.md", "sub/b.md"]),
        ("sub", "..", ["../a.md", "../sub/b.md"]),
        (".", "./sub/", ["sub/b.md"]),
    ],
)
def test_a_folder_can_be_named_with_dots(folder, monkeypatch, capsys, current, name, shown):
    write_pages(folder, "a.md", "sub/b.md", ".git/c.md")
    monkeypatch.chdir(folder / current)

    assert main(["--list", name]) == 0

    assert capsys.readouterr().out == listed(*shown)


def test_symlinks_to_folders_are_followed_only_when_named(folder, capsys):
    write_pages(folder, "docs/a.md", "other/b.md")
    (folder / "docs" / "loop").symlink_to(folder / "docs", target_is_directory=True)
    (folder / "docs" / "other").symlink_to(folder / "other", target_is_directory=True)
    (folder / "docs" / "file.md").symlink_to(folder / "other" / "b.md")

    assert main(["--list", "docs"]) == 0
    assert capsys.readouterr().out == "docs/a.md:1: to-a.md\ndocs/file.md:1: to-b.md\n"
    assert main(["--list", "docs/other"]) == 0
    assert capsys.readouterr().out == listed("docs/other/b.md")


def test_files_folders_and_a_dash_are_read_in_the_order_given(folder, stdin, capsys):
    # `z.txt` is read: the endings count only for files found in a folder.
    write_pages(folder, "z.txt", "docs/b.md", "docs/a.md", "a.md")
    stdin("[s](s.md)\n")

    assert main(["--list", "z.txt", "docs", "-", "a.md"]) == 0

    assert capsys.readouterr().out == (
        listed("z.txt", "docs/a.md", "docs/b.md") + "-:1: s.md\n" + listed("a.md")
    )


@pytest.mark.parametrize(
    ("names", "shown"),
    [
        (["a.md", "a.md"], ["a.md"]),
        (["a.md", "docs/b.md", "./a.md", "docs/../a.md"], ["a.md", "docs/b.md"]),
        (["docs/guide/c.md", "docs"], ["docs/guide/c.md", "docs/b.md"]),
        (["docs", "docs/b.md"], ["docs/b.md", "docs/guide/c.md"]),
        (["docs", "docs/guide"], ["docs/b.md", "docs/guide/c.md"]),
        (["docs/guide", "docs"], ["docs/guide/c.md", "docs/b.md"]),
    ],
)
def test_a_file_reached_more_than_once_is_read_at_its_first_place(folder, capsys, names, shown):
    write_pages(folder, "a.md", "docs/b.md", "docs/guide/c.md")

    assert main(["--list", *names]) == 0

    assert capsys.readouterr().out == listed(*shown)


def test_a_file_named_by_its_absolute_path_too_is_read_once(folder, capsys):
    write_pages(folder, "docs/a.md")

    assert main(["--list", "docs", str(folder / "docs" / "a.md")]) == 0

    assert capsys.readouterr().out == listed("docs/a.md")


def test_a_symlink_to_a_file_is_another_file(folder, capsys):
    write_pages(folder, "a.md")
    (folder / "b.md").symlink_to("a.md")

    assert main(["--list", "a.md", "b.md"]) == 0

    assert capsys.readouterr().out == "a.md:1: to-a.md\nb.md:1: to-a.md\n"


def test_a_dash_is_read_each_time_and_is_not_the_file_of_that_name(folder, stdin, capsys):
    write_pages(folder, "-")
    stdin("[s](s.md) [t](t.md)\n")

    # The second `-` finds nothing left to read; `./-` is a file.
    assert main(["--count", "-", "-", "./-"]) == 0

    assert capsys.readouterr().out == "-: 2\n-: 0\n-: 1\n"


@pytest.mark.parametrize("options", [[], ["--list"], ["--count"]])
def test_a_folder_without_markdown_files_prints_nothing(folder, capsys, options):
    write_pages(folder, "docs/notes.txt", "docs/.hidden/a.md")

    assert main(["--quiet", *options, "docs"]) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_missing_paths_are_named_as_given_among_folders(folder, capsys):
    write_pages(folder, "docs/a.md", "last/b.md")

    # Reported each time it is named: only a file that was read is not read again.
    assert main(["--list", "docs", "./missing/", "", "./missing/", "last"]) == 1

    captured = capsys.readouterr()
    assert captured.out == listed("docs/a.md", "last/b.md")
    assert captured.err == (
        "linkcheck: ./missing/: no such file\n"
        "linkcheck: : no such file\n"
        "linkcheck: ./missing/: no such file\n"
    )


def test_help_describes_folders(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert (
        "folders to read the .md and .markdown files in, "
        "also in subfolders except dot folders and node_modules; - reads standard input"
    ) in text


def test_json_is_one_list_of_the_broken_links_of_all_files(folder, capsys):
    (folder / "docs").mkdir()
    (folder / "docs" / "a.md").write_text("# Title\n", encoding="utf-8")
    first = "[ok](docs/a.md) [x](x.md)\n\n[title](docs/a.md#title) [y](docs/a.md#y)\n"
    (folder / "first.md").write_text(first, encoding="utf-8")
    second = "[x](x.md)\n[ok](first.md) [z](z.md?a=1&amp;b=2)\n"
    (folder / "second.md").write_text(second, encoding="utf-8")

    assert main(["--format", "json", "second.md", "./first.md"]) == 1

    captured = capsys.readouterr()
    # `==` on the parsed objects: each has these keys and no others, and `line` is a number.
    assert json.loads(captured.out) == [
        {"file": "second.md", "line": 1, "link": "x.md", "reason": "file not found"},
        {"file": "second.md", "line": 2, "link": "z.md?a=1&b=2", "reason": "file not found"},
        {"file": "first.md", "line": 1, "link": "x.md", "reason": "file not found"},
        {"file": "first.md", "line": 3, "link": "docs/a.md#y", "reason": "heading not found"},
    ]
    assert captured.out.endswith("]\n")
    assert captured.err == "7 links checked, 4 broken\n"


def test_json_has_the_same_values_as_the_text_lines(folder, stdin, monkeypatch, capsys):
    monkeypatch.setattr("linkcheck.cli.web_problem", lambda address, timeout: "404")
    write_pages(folder, "docs/b.md", "docs/a.md")
    text = '[w](https://example.com/gone#part)\n[q](a"b.md) [u](\u00fc.md)\n'

    stdin(text)
    assert main(["docs", "-"]) == 1
    lines = capsys.readouterr().out.splitlines()
    stdin(text)
    assert main(["--format", "json", "docs", "-"]) == 1
    out = capsys.readouterr().out

    links = json.loads(out)
    assert [f"{x['file']}:{x['line']}: {x['link']}: {x['reason']}" for x in links] == lines
    assert links == [
        {"file": "docs/a.md", "line": 1, "link": "to-a.md", "reason": "file not found"},
        {"file": "docs/b.md", "line": 1, "link": "to-b.md", "reason": "file not found"},
        {"file": "-", "line": 1, "link": "https://example.com/gone#part", "reason": "404"},
        {"file": "-", "line": 2, "link": 'a"b.md', "reason": "file not found"},
        {"file": "-", "line": 2, "link": "\u00fc.md", "reason": "file not found"},
    ]
    # Other characters are escaped, so the output does not depend on the locale.
    assert out.isascii()


def test_json_without_a_broken_link_is_an_empty_list(folder, capsys):
    (folder / "page.md").write_text("[a](page.md)\n", encoding="utf-8")

    assert main(["--format", "json", "page.md"]) == 0

    captured = capsys.readouterr()
    assert captured.out == "[]\n"
    assert captured.err == "1 link checked, 0 broken\n"


@pytest.mark.parametrize(
    ("names", "status"),
    [
        (["good.md"], 0),
        (["broken.md"], 1),
        (["broken.md", "good.md"], 1),
        (["missing.md"], 1),
        (["missing.md", "good.md"], 1),
    ],
)
def test_the_exit_code_is_the_same_for_json_and_text(folder, names, status):
    (folder / "good.md").write_text("[a](good.md)\n", encoding="utf-8")
    (folder / "broken.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert main(["--format", "text", *names]) == status
    assert main(["--format", "json", *names]) == status


def test_json_does_not_list_a_missing_input_file(folder, capsys):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert main(["--quiet", "--format", "json", "missing.md", "page.md"]) == 1

    captured = capsys.readouterr()
    assert json.loads(captured.out) == [
        {"file": "page.md", "line": 1, "link": "a.md", "reason": "file not found"}
    ]
    assert captured.err == "linkcheck: missing.md: no such file\n"


BROKEN_IN_PAGE = [{"file": "page.md", "line": 1, "link": "a.md", "reason": "file not found"}]


@pytest.mark.parametrize("names", [["bad.md", "page.md"], ["page.md", "bad.md"]])
def test_json_is_still_printed_when_a_file_is_not_utf_8(folder, capsys, names):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    (folder / "bad.md").write_bytes(b"[b](b.md) \xff\n")

    assert main(["--quiet", "--format", "json", *names]) == 1

    captured = capsys.readouterr()
    assert json.loads(captured.out) == BROKEN_IN_PAGE
    assert captured.err == "linkcheck: bad.md: cannot be read: not valid UTF-8\n"


@pytest.mark.parametrize("names", [["bad.md", "page.md"], ["page.md", "bad.md"]])
def test_json_is_still_printed_when_a_file_cannot_be_opened(folder, monkeypatch, capsys, names):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    (folder / "bad.md").write_text("[b](b.md)\n", encoding="utf-8")
    read_text = Path.read_text

    # Not `chmod`: root can read a file of mode 000.
    def refuse(path, *args, **kwargs):
        if path.name == "bad.md":
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)

    assert main(["--quiet", "--format", "json", *names]) == 1

    captured = capsys.readouterr()
    assert json.loads(captured.out) == BROKEN_IN_PAGE
    assert captured.err == "linkcheck: bad.md: cannot be read: Permission denied\n"


@pytest.mark.parametrize("names", [["-", "page.md"], ["page.md", "-"]])
def test_json_is_still_printed_when_standard_input_is_not_utf_8(folder, monkeypatch, capsys, names):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"[b](b.md) \xff\n")))

    assert main(["--quiet", "--format", "json", *names]) == 1

    captured = capsys.readouterr()
    assert json.loads(captured.out) == BROKEN_IN_PAGE
    assert captured.err == "linkcheck: -: cannot be read: not valid UTF-8\n"


# The options for each mode of the text format, and what it prints for a page with a broken link.
TEXT_MODES = pytest.mark.parametrize(
    ("options", "out"),
    [
        ([], "page.md:1: a.md: file not found\n"),
        (["--list"], "page.md:1: a.md\n"),
        (["--count"], "page.md: 1\n"),
    ],
)


@TEXT_MODES
@pytest.mark.parametrize("names", [["bad.md", "page.md"], ["page.md", "bad.md"]])
def test_a_file_that_is_not_utf_8_is_named_and_the_others_are_read(
    folder, capsys, options, out, names
):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    (folder / "bad.md").write_bytes(b"[b](b.md) \xff\n")

    assert main(["--quiet", *options, *names]) == 1

    captured = capsys.readouterr()
    assert captured.out == out
    assert captured.err == "linkcheck: bad.md: cannot be read: not valid UTF-8\n"


@TEXT_MODES
@pytest.mark.parametrize("names", [["bad.md", "page.md"], ["page.md", "bad.md"]])
def test_a_file_that_cannot_be_opened_is_named_and_the_others_are_read(
    folder, monkeypatch, capsys, options, out, names
):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    (folder / "bad.md").write_text("[b](b.md)\n", encoding="utf-8")
    read_text = Path.read_text

    # Not `chmod`: root can read a file of mode 000.
    def refuse(path, *args, **kwargs):
        if path.name == "bad.md":
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)

    assert main(["--quiet", *options, *names]) == 1

    captured = capsys.readouterr()
    assert captured.out == out
    assert captured.err == "linkcheck: bad.md: cannot be read: Permission denied\n"


@TEXT_MODES
@pytest.mark.parametrize("names", [["-", "page.md"], ["page.md", "-"]])
def test_standard_input_that_is_not_utf_8_is_named_and_the_others_are_read(
    folder, monkeypatch, capsys, options, out, names
):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"[b](b.md) \xff\n")))

    assert main(["--quiet", *options, *names]) == 1

    captured = capsys.readouterr()
    assert captured.out == out
    assert captured.err == "linkcheck: -: cannot be read: not valid UTF-8\n"


def test_an_unreadable_file_in_a_folder_is_named_with_the_folder(folder, capsys):
    (folder / "docs").mkdir()
    (folder / "docs" / "bad.md").write_bytes(b"[b](b.md) \xff\n")
    (folder / "docs" / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert main(["--quiet", "docs"]) == 1

    captured = capsys.readouterr()
    assert captured.out == f"{Path('docs/page.md')}:1: a.md: file not found\n"
    assert captured.err == f"linkcheck: {Path('docs/bad.md')}: cannot be read: not valid UTF-8\n"


@pytest.mark.parametrize("option", ["--count", "--list"])
def test_json_with_count_or_list_is_a_usage_error(folder, capsys, option):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    with pytest.raises(SystemExit) as stop:
        main([option, "--format", "json", "page.md"])

    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"json not allowed with argument {option}" in captured.err


@pytest.mark.parametrize(
    ("options", "status", "out"),
    [
        ([], 1, "page.md:1: a.md: file not found\n"),
        (["--list"], 0, "page.md:1: a.md\n"),
        (["--count"], 0, "page.md: 1\n"),
    ],
)
def test_text_is_the_default_format(folder, capsys, options, status, out):
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert main([*options, "page.md"]) == status
    without_format = capsys.readouterr().out
    assert main([*options, "--format", "text", "page.md"]) == status

    assert capsys.readouterr().out == without_format == out


def test_help_describes_format(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "--format {text,json,github} how to print the broken links" in text


@pytest.fixture
def timeouts(monkeypatch):
    """Answer each https request with status 200; the timeout that each one was given."""
    given = []

    def answer(handler, request):
        given.append(request.timeout)
        response = addinfourl(io.BytesIO(), Message(), request.full_url, 200)
        response.msg = "OK"
        return response

    monkeypatch.setattr(HTTPSHandler, "https_open", answer)
    return given


def write_table(folder, *lines):
    """Write a pyproject.toml whose `[tool.linkcheck]` table has the lines."""
    text = "\n".join(["[tool.linkcheck]", *lines, ""])
    (folder / "pyproject.toml").write_text(text, encoding="utf-8")


def refusal(capsys, *options):
    """Run linkcheck on page.md, which must be refused; return the error without the usage."""
    with pytest.raises(SystemExit) as stop:
        main([*options, "page.md"])

    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    # The usage names `--ignore` and `--timeout`, so it must not count as naming a key.
    return captured.err.partition("linkcheck: error: ")[2]


def test_ignore_is_read_from_pyproject(folder, no_web_check, capsys):
    write_table(folder, 'ignore = ["https://internal.example.com/*", "docs/*"]')
    text = "[a](https://internal.example.com/wiki/a) [b](docs/b.md) [c](c.md)\n"
    (folder / "page.md").write_text(text, encoding="utf-8")

    assert main(["page.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == "page.md:1: c.md: file not found\n"
    assert captured.err == "1 link checked, 1 broken\n"


@pytest.mark.parametrize("value", ["5", "0.5"])
def test_timeout_is_read_from_pyproject(folder, timeouts, value):
    write_table(folder, f"timeout = {value}")
    (folder / "page.md").write_text("[a](https://example.com/a)\n", encoding="utf-8")

    assert main(["page.md"]) == 0

    assert timeouts == [float(value)]


# 10 is the built-in default.
@pytest.mark.parametrize("value", ["3", "10"])
def test_the_timeout_option_beats_pyproject(folder, timeouts, value):
    write_table(folder, "timeout = 5")
    (folder / "page.md").write_text("[a](https://example.com/a)\n", encoding="utf-8")

    assert main(["--timeout", value, "page.md"]) == 0

    assert timeouts == [float(value)]


def test_the_ignore_option_adds_to_pyproject(folder, capsys):
    write_table(folder, 'ignore = ["docs/*"]')
    (folder / "page.md").write_text("[a](docs/a.md) [b](b.md) [c](c.md)\n", encoding="utf-8")

    assert main(["--ignore", "b.md", "page.md"]) == 1

    assert capsys.readouterr().out == "page.md:1: c.md: file not found\n"


@pytest.mark.parametrize(
    ("option", "out"), [("--list", "page.md:1: b.md\n"), ("--count", "page.md: 2\n")]
)
def test_ignore_in_pyproject_acts_like_the_option_with_list_and_count(folder, capsys, option, out):
    (folder / "page.md").write_text("[a](docs/a.md) [b](b.md)\n", encoding="utf-8")
    assert main([option, "--ignore", "docs/*", "page.md"]) == 0
    with_option = capsys.readouterr().out
    write_table(folder, 'ignore = ["docs/*"]')

    assert main([option, "page.md"]) == 0

    assert capsys.readouterr().out == with_option == out


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("ignores = []", "'ignores'"),
        ("list = true", "'list'"),
        ('ignore = "docs/*"', "tool.linkcheck.ignore"),
        ('ignore = ["docs/*", 1]', "tool.linkcheck.ignore"),
        ('timeout = "5"', "tool.linkcheck.timeout"),
        ("timeout = true", "tool.linkcheck.timeout"),
        ("timeout = [5]", "tool.linkcheck.timeout"),
        ("timeout = 0", "tool.linkcheck.timeout"),
        ("timeout = -0.5", "tool.linkcheck.timeout"),
        ("timeout = nan", "tool.linkcheck.timeout"),
        ("timeout = inf", "tool.linkcheck.timeout"),
        ("timeout = 1e300", "tool.linkcheck.timeout"),
        # Whole numbers that are too large for a float, and for `str`.
        (f"timeout = 1{'0' * 400}", "tool.linkcheck.timeout"),
        (f"timeout = 0x{'f' * 5000}", "tool.linkcheck.timeout"),
    ],
)
def test_a_bad_key_or_value_in_pyproject_is_refused(folder, capsys, line, key):
    write_table(folder, line)
    # Broken, so that a check of the page would print it.
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert key in refusal(capsys)


@pytest.mark.parametrize(
    ("line", "options", "key"),
    [
        ("timeout = 0", ["--timeout", "3"], "tool.linkcheck.timeout"),
        ('ignore = "docs/*"', ["--ignore", "docs/*"], "tool.linkcheck.ignore"),
    ],
)
def test_a_bad_value_in_pyproject_is_refused_with_the_option_too(
    folder, capsys, line, options, key
):
    write_table(folder, line)
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert key in refusal(capsys, *options)


@pytest.mark.parametrize("text", ["[tool]\nlinkcheck = 5\n", "[[tool.linkcheck]]\ntimeout = 5\n"])
def test_a_linkcheck_that_is_not_a_table_in_pyproject_is_refused(folder, capsys, text):
    (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert "tool.linkcheck" in refusal(capsys)


@pytest.mark.parametrize(
    "content",
    [
        b"[tool.linkcheck\n",
        b'[tool.linkcheck]\nignore = ["caf\xe9"]\n',
        # Python refuses to read a decimal number this long.
        b"[tool.linkcheck]\ntimeout = " + b"1" * 5000 + b"\n",
    ],
    ids=["not TOML", "not UTF-8", "long number"],
)
def test_a_pyproject_that_cannot_be_read_is_refused(folder, capsys, content):
    (folder / "pyproject.toml").write_bytes(content)
    (folder / "page.md").write_text("[a](a.md)\n", encoding="utf-8")

    assert "pyproject.toml" in refusal(capsys)


@pytest.mark.parametrize("option", ["--help", "--version"])
def test_help_and_version_work_with_a_bad_pyproject(folder, capsys, option):
    (folder / "pyproject.toml").write_text("[tool.linkcheck\n", encoding="utf-8")

    with pytest.raises(SystemExit) as stop:
        main([option])

    assert stop.value.code == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        '[project]\nname = "x"\n',
        "[tool.ruff]\nline-length = 100\n",
        "tool = 5\n",
        "[tool.linkcheck]\n",
    ],
)
def test_without_options_in_pyproject_nothing_changes(folder, timeouts, capsys, text):
    if text is not None:
        (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    page = "[a](https://example.com/a) [b](b.md) [c](c.md)\n"
    (folder / "page.md").write_text(page, encoding="utf-8")

    assert main(["--ignore", "c.md", "page.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == "page.md:1: b.md: file not found\n"
    assert captured.err == "2 links checked, 1 broken\n"
    assert timeouts == [10]


def test_only_the_pyproject_of_the_current_folder_is_read(folder, monkeypatch, capsys):
    write_table(folder, 'ignore = ["*"]')
    (folder / "current" / "docs").mkdir(parents=True)
    write_table(folder / "current" / "docs", 'ignore = ["*"]')
    (folder / "current" / "docs" / "page.md").write_text("[a](a.md)\n", encoding="utf-8")
    monkeypatch.chdir(folder / "current")

    assert main(["docs/page.md"]) == 1

    assert capsys.readouterr().out == "docs/page.md:1: a.md: file not found\n"
