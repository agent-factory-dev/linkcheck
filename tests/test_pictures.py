"""The link around a picture: `[![text](picture)](page)`."""

import time

import pytest

from linkcheck.cli import main

DEFINITIONS = "\n[pic]: pic.svg\n[page]: ref.md\n"


@pytest.fixture
def listed(tmp_path, capsys):
    """List the links of a text, each as `line: address`."""

    def list_links(text):
        page = tmp_path / "page.md"
        page.write_text(f"{text}\n{DEFINITIONS}", encoding="utf-8")
        assert main(["--list", str(page)]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert all(line.startswith(f"{page}:") for line in lines)
        return [line.removeprefix(f"{page}:") for line in lines]

    return list_links


@pytest.mark.parametrize(
    ("text", "links"),
    [
        ("[![a](a.svg)](page.md)", ["1: a.svg", "1: page.md"]),
        ("[Before ![a](a.svg) after](page.md)", ["1: a.svg", "1: page.md"]),
        ("[![a](a.svg) and ![b](b.svg)](page.md)", ["1: a.svg", "1: b.svg", "1: page.md"]),
        ("[![a][pic]][page]", ["1: pic.svg", "1: ref.md"]),
        ("[![a](a.svg)][page]", ["1: a.svg", "1: ref.md"]),
        ("[![a][pic]](page.md)", ["1: pic.svg", "1: page.md"]),
        # Each address has its own line.
        ("[![a](\na.svg)\n](\npage.md)", ["2: a.svg", "4: page.md"]),
        ("[Before\n![a](a.svg)\nafter](page.md)", ["2: a.svg", "3: page.md"]),
        ("[![a](a.svg)\nand\n![b](b.svg)](page.md)", ["1: a.svg", "3: b.svg", "3: page.md"]),
        ("[![a\n][pic]\n][page]", ["2: pic.svg", "3: ref.md"]),
        ("[![a](a.svg)\n][page]", ["1: a.svg", "2: ref.md"]),
        ("[![a][pic]\n](page.md)", ["1: pic.svg", "2: page.md"]),
    ],
)
def test_the_link_around_a_picture_is_listed_with_the_picture(listed, text, links):
    assert listed(text) == links


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        # The other ways to write the addresses.
        ("[![pic]](page.md)", ["pic.svg", "page.md"]),
        ("[![pic][]](page.md)", ["pic.svg", "page.md"]),
        ("[![a](<a b.svg>)](<my page.md>)", ["a b.svg", "my page.md"]),
        ("[![a](a.svg \"A\")](page.md 'Page')", ["a.svg", "page.md"]),
        (r"[![a](a_(1).svg)](my\_page_(2).md)", ["a_(1).svg", "my_page_(2).md"]),
        ("[![a](a.svg)](page.md?x=1&amp;y=2)", ["a.svg", "page.md?x=1&y=2"]),
        # Brackets in the text of the link and of the picture.
        ("[[1] ![a](a.svg) [2]](page.md)", ["a.svg", "page.md"]),
        ("[![a [main]](a.svg)](page.md)", ["a.svg", "page.md"]),
        ("[![a [main]](a.svg)][page]", ["a.svg", "ref.md"]),
        ("[![a [main]][pic]](page.md)", ["pic.svg", "page.md"]),
        (r"[\[ ![a](a.svg) \]](page.md)", ["a.svg", "page.md"]),
        # A bracket that is never closed, before the link.
        ("[x [![a](a.svg)](page.md)", ["a.svg", "page.md"]),
        # An escaped `!` before the link does not make it a picture.
        (r"\![![a](a.svg)](page.md)", ["a.svg", "page.md"]),
        # More than one such link, and links next to them.
        (
            "[x](x.md) [![a](a.svg)](a.md) [![b](b.svg)](b.md) [y](y.md) [page]",
            ["x.md", "a.svg", "a.md", "b.svg", "b.md", "y.md", "ref.md"],
        ),
        # What stands in the address or the title is not found a second time.
        ('[![a](a.svg)](page.md "[x](x.md) [pic]") [y](y.md)', ["a.svg", "page.md", "y.md"]),
        ("[![a](a.svg)](page.md?[pic])", ["a.svg", "page.md?[pic]"]),
        # Nor is a bare address in the text, as in any other link.
        ("[![a](a.svg) <https://example.com>](page.md)", ["a.svg", "page.md"]),
        (
            "[x <https://example.com> [![a](a.svg)](page.md)",
            ["https://example.com", "a.svg", "page.md"],
        ),
        # Comments in the link, and a `<!--` in a title, which starts none.
        ("[![a](a.svg) <!-- ](x.md) -->](page.md)", ["a.svg", "page.md"]),
        ("<!-- [![a](a.svg)](page.md) --> [b](b.md)", ["b.md"]),
        (
            '[![a](a.svg "<!--")](page.md "<!--") [b](b.md) <!-- [c](c.md) --> [d](d.md)',
            ["a.svg", "page.md", "b.md", "d.md"],
        ),
    ],
)
def test_ways_to_write_the_link_around_a_picture(listed, text, targets):
    assert listed(text) == [f"1: {target}" for target in targets]


@pytest.mark.parametrize(
    ("text", "targets"),
    [
        (r"\[![a](a.svg)](page.md)", ["a.svg"]),
        (r"[![a](a.svg)\](page.md)", ["a.svg"]),
        ("![a](a.svg)](page.md)", ["a.svg"]),
        ("[![a](a.svg)] (page.md)", ["a.svg"]),
        ("[![a](a.svg)][unknown]", ["a.svg"]),
        ("[x](x.md) ![a](a.svg)](page.md)", ["x.md", "a.svg"]),
        # A picture in the text of a picture.
        ("![b ![a](a.svg)](b.svg)", ["a.svg"]),
        # A link cannot stand in another one, so the outer brackets are plain text.
        ("[![a](a.svg) [x](x.md)](page.md)", ["a.svg", "x.md"]),
        ("[![a](a.svg) [page]](page.md)", ["a.svg", "ref.md"]),
        # No picture in the text: `!` is escaped, or the id has no definition.
        (r"[\![pic]](page.md)", ["pic.svg"]),
        ("[![a][unknown]](page.md)", []),
        # In the title of another link.
        ('[x](x.md "[![a](a.svg)](page.md)")', ["x.md"]),
    ],
)
def test_what_is_no_link_around_a_picture_is_not_listed(listed, text, targets):
    assert listed(text) == [f"1: {target}" for target in targets]


@pytest.mark.parametrize("use", ["[![CI](badge.svg)](gone.md)", "[![CI][badge]](gone.md)"])
def test_the_broken_target_of_a_clickable_picture_is_reported(tmp_path, monkeypatch, capsys, use):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "badge.svg").touch()
    (tmp_path / "page.md").write_text(f"# Page\n\n{use}\n\n[badge]: badge.svg\n", encoding="utf-8")

    assert main(["page.md"]) == 1
    assert capsys.readouterr().out == "page.md:3: gone.md: file not found\n"

    (tmp_path / "gone.md").touch()
    assert main(["page.md"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "repeated", ["[![a](", "[", "![", "[![", "[![a](a.svg) ", "[![a][pic] ", "[![a](a.svg)]("]
)
@pytest.mark.parametrize("comment", ["", "<!-- c -->"])
def test_many_unclosed_brackets_are_read_quickly(listed, repeated, comment):
    # The time of this process, not of the clock: other work on the machine does not count.
    start = time.process_time()

    listed(repeated * 20_000 + comment)

    assert time.process_time() - start < 5


def test_help_describes_the_link_around_a_picture(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    assert "the link around a picture" in " ".join(capsys.readouterr().out.split())
