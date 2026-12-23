import io
import os
import string
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from linkcheck.cli import main

# The installed command, for tests that need a process with real pipes.
LINKCHECK = Path(sys.executable).parent / "linkcheck"


def test_lists_the_links_of_a_file(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("See [a](https://example.com/a) and [b](docs/b.md).\n", encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == f"{page}: https://example.com/a\n{page}: docs/b.md\n"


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

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == (
        f"{page}: https://a.example\n{page}: https://b.example\n{page}: docs/c.md\n"
    )


@pytest.mark.parametrize(
    "link",
    ["[a]( b.md)", "[a](b.md )", "[a]( b.md )", "[a](  b.md  )", '[a]( b.md "Title" )'],
)
def test_spaces_around_the_address_are_not_part_of_it(tmp_path, capsys, link):
    page = tmp_path / "page.md"
    page.write_text(f"[one](1.md) and {link} and [two](2.md)\n", encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == f"{page}: 1.md\n{page}: b.md\n{page}: 2.md\n"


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

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        (r"[a\](a.md)", []),
        (r"[a \] b](b.md)", ["b.md"]),
        (r"[a\\](b.md)", ["b.md"]),
        (r"[a\\\](a.md)", []),
        (r"[a\](a.md) [b](b.md)", ["b.md"]),
        # A backslash at the end of a line is a hard line break, not an escape.
        ("[a\\\nb](b.md)", ["b.md"]),
    ],
)
def test_an_escaped_bracket_does_not_end_the_link_text(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(text, encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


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

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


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

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


@pytest.mark.parametrize("mark", string.punctuation)
def test_each_punctuation_mark_can_be_escaped_in_the_address(tmp_path, capsys, mark):
    page = tmp_path / "page.md"
    page.write_text(f"[a](a\\{mark}b.md)\n", encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == f"{page}: a{mark}b.md\n"


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        ("[one](1.md) <!-- [old](old.md) --> [two](2.md)", ["1.md", "2.md"]),
        ("[one](1.md)\n<!--\n[old](old.md)\n[older](older.md)\n-->\n[two](2.md)", ["1.md", "2.md"]),
        (
            "[one](1.md) <!-- [x](x.md) --> [two](2.md)\n<!-- [y](y.md)\n--> [three](3.md)",
            ["1.md", "2.md", "3.md"],
        ),
        ("[text]<!-- not a link -->(a.md) [b](b.md)", ["b.md"]),
        (r"\<!-- [shown](a.md) --> [b](b.md)", ["a.md", "b.md"]),
        ("[one](1.md) <!-- [two](2.md)", ["1.md", "2.md"]),
        # `<!-->` and `<!--->` are whole comments, with nothing in them.
        ("<!--> [a](a.md) <!-- [x](x.md) --> [b](b.md)", ["a.md", "b.md"]),
        ("<!---> [a](a.md) <!-- [x](x.md) --> [b](b.md)", ["a.md", "b.md"]),
        ("<!-->\n[a](a.md)\n<!--\n[x](x.md)\n-->\n[b](b.md)", ["a.md", "b.md"]),
        ("<!----> [a](a.md) <!-- [x](x.md) --> [b](b.md)", ["a.md", "b.md"]),
    ],
)
def test_links_in_html_comments_are_not_listed(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        (
            '[x](x.md "<!--") [a](a.md) <!-- [old](old.md) --> [b](b.md)',
            ["x.md", "a.md", "b.md"],
        ),
        (
            "[x](x.md '<!--') [a](a.md) <!-- [old](old.md) --> [b](b.md)",
            ["x.md", "a.md", "b.md"],
        ),
        (
            "[x](x.md (<!--)) [a](a.md) <!-- [old](old.md) --> [b](b.md)",
            ["x.md", "a.md", "b.md"],
        ),
        ('[x](x.md "<!--") [y](y.md "-->")', ["x.md", "y.md"]),
        ('[x](x.md "<!--")\n[a](a.md)\n<!-- note -->', ["x.md", "a.md"]),
        # The escaped `)` does not end the address, so the title is still a title.
        (r'[x](x\).md "<!--") [a](a.md) <!-- c -->', ["x).md", "a.md"]),
        # Real comments in the link itself, before and after its title.
        ('[x <!-- ] --> y](x.md "<!--") [a](a.md) <!-- c -->', ["x.md", "a.md"]),
        ('[x](<!-- c --> x.md <!-- c --> "<!--" <!-- c -->) [a](a.md)', ["x.md", "a.md"]),
    ],
)
def test_a_comment_opener_in_a_link_title_is_title_text(tmp_path, capsys, text, targets):
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n", encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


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

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == "".join(f"{page}: {target}\n" for target in targets)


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

    assert main([str(page)]) == 0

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

    assert main([str(first), str(missing), str(last)]) == 1

    captured = capsys.readouterr()
    assert captured.out == f"{first}: a.md\n{last}: b.md\n"
    assert captured.err == f"linkcheck: {missing}: no such file\n"


def test_each_missing_file_is_named_in_the_order_given(tmp_path, capsys):
    # The `/./` checks that a path is shown as given, not normalized.
    missing = [f"{tmp_path}/./z.md", f"{tmp_path}/a.md"]

    assert main(missing) == 1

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

    assert main(["-"]) == 0

    assert capsys.readouterr().out == "-: b.md\n"


def test_standard_input_is_read_as_utf_8(stdin, capsys):
    stdin("[café](café.md)\n")

    assert main(["-"]) == 0

    assert capsys.readouterr().out == "-: café.md\n"


def test_a_dash_after_a_file_name_is_read_after_it(tmp_path, stdin, capsys):
    page = tmp_path / "page.md"
    page.write_text("[a](a.md)\n", encoding="utf-8")
    stdin("[b](b.md)\n")

    assert main([str(page), "-"]) == 0

    assert capsys.readouterr().out == f"{page}: a.md\n-: b.md\n"


def test_a_dash_between_file_names_is_read_in_its_turn(tmp_path, stdin, capsys):
    first = tmp_path / "first.md"
    first.write_text("[a](a.md)\n", encoding="utf-8")
    last = tmp_path / "last.md"
    last.write_text("[c](c.md)\n", encoding="utf-8")
    stdin("[b](b.md)\n")

    assert main([str(first), "-", str(last)]) == 0

    assert capsys.readouterr().out == f"{first}: a.md\n-: b.md\n{last}: c.md\n"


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
        [LINKCHECK, page], stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8"
    ) as process:
        first_line = process.stdout.readline()
        process.stdout.close()
        errors = process.stderr.read()

    assert first_line == f"{page}: missing-0.md\n"
    assert errors == ""
    assert process.returncode == 1


@pytest.mark.parametrize("options", [[], ["--count"]])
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
    lines = {"one.md": "one.md: a.md\n", "two.md": "two.md: b.md\n"}
    read_end, write_end = os.pipe()
    os.close(read_end)

    try:
        result = subprocess.run(
            [LINKCHECK, *names],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=write_end,
            encoding="utf-8",
        )
    finally:
        os.close(write_end)

    assert result.stdout == "".join(lines.get(name, "") for name in names)
    assert result.returncode == 1
