import io

import pytest

from linkcheck.cli import main
from linkcheck.headings import find_anchors


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The current folder of the test, empty at the start."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def check(folder, monkeypatch, capsys):
    """Run linkcheck on a page.md, or on standard input; return the exit code and the output."""

    def run(text, name="page.md"):
        if name == "-":
            stream = io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="ascii")
            monkeypatch.setattr("sys.stdin", stream)
        else:
            (folder / name).write_text(text, encoding="utf-8")
        status = main(["--quiet", name])
        captured = capsys.readouterr()
        assert captured.err == ""
        return status, captured.out

    return run


@pytest.fixture
def found(folder, check):
    """Which of the anchors a markdown text has, by links to them from another file."""

    def run(text, anchors):
        (folder / "other.md").write_text(text, encoding="utf-8")
        _, output = check("".join(f"[a](other.md#{anchor})\n" for anchor in anchors))
        lines = output.splitlines()
        return [
            anchor
            for line, anchor in enumerate(anchors, start=1)
            if f"page.md:{line}: other.md#{anchor}: heading not found" not in lines
        ]

    return run


# What is printed, and the exit code.


@pytest.mark.parametrize("name", ["page.md", "-", "notes.txt"])
def test_a_link_to_a_missing_heading_of_the_page_is_reported(check, name):
    text = "# Title\n\n[a](#missing) [b](#title)\n"

    assert check(text, name) == (1, f"{name}:3: #missing: heading not found\n")


def test_a_link_to_a_missing_heading_of_another_file_is_reported(folder, check):
    (folder / "other.md").write_text("# Title\n", encoding="utf-8")

    # `#page` is a heading here, but not in other.md.
    assert check("# Page\n\n[a](other.md#missing) [b](other.md#title) [c](other.md#page)\n") == (
        1,
        "page.md:3: other.md#missing: heading not found\n"
        "page.md:3: other.md#page: heading not found\n",
    )


def test_only_the_missing_file_is_reported_when_the_file_does_not_exist(check):
    assert check("[a](other.md#missing)\n") == (1, "page.md:1: other.md#missing: file not found\n")


def test_the_other_file_is_found_from_the_folder_of_the_page(folder, check):
    (folder / "docs").mkdir()
    (folder / "docs" / "my file.md").write_text("# Title\n", encoding="utf-8")
    (folder / "my file.md").write_text("# Other\n", encoding="utf-8")

    assert check("[a](my%20file.md#title) [b](my%20file.md?q#other)\n", "docs/page.md") == (
        1,
        "docs/page.md:1: my%20file.md?q#other: heading not found\n",
    )


def test_headings_are_checked_offline_but_not_with_list_or_count(folder, capsys):
    (folder / "page.md").write_text("[a](#missing)\n", encoding="utf-8")

    assert main(["--offline", "page.md"]) == 1
    assert capsys.readouterr().out == "page.md:1: #missing: heading not found\n"
    assert main(["--list", "page.md"]) == 0
    assert capsys.readouterr().out == "page.md:1: #missing\n"
    assert main(["--count", "page.md"]) == 0
    assert capsys.readouterr().out == "page.md: 1\n"


def test_the_headings_of_one_page_are_not_used_for_the_next(folder, capsys):
    (folder / "one.md").write_text("# One\n\n[a](#one) [b](#two)\n", encoding="utf-8")
    (folder / "two.md").write_text("# Two\n\n[a](#one) [b](#two)\n", encoding="utf-8")

    assert main(["one.md", "two.md"]) == 1

    assert capsys.readouterr().out == (
        "one.md:3: #two: heading not found\ntwo.md:3: #one: heading not found\n"
    )


def test_a_linked_file_is_parsed_once_however_links_spell_its_path(folder, capsys, monkeypatch):
    (folder / "docs").mkdir()
    (folder / "docs" / "a.md").write_text("# Title\n", encoding="utf-8")
    (folder / "page.md").write_text(
        "[a](docs/a.md#title) [b](./docs/a.md#title) [c](docs/../docs/a.md#no)\n", encoding="utf-8"
    )
    (folder / "docs" / "b.md").write_text("[a](a.md#title)\n", encoding="utf-8")
    parsed = []

    def find(text):
        parsed.append(text)
        return find_anchors(text)

    monkeypatch.setattr("linkcheck.cli.find_anchors", find)

    assert main(["page.md", "docs/b.md"]) == 1

    assert capsys.readouterr().out == "page.md:1: docs/../docs/a.md#no: heading not found\n"
    assert parsed == ["# Title\n"]


# Which files are checked.

HEADINGS = "## Install it\n\n## What's new?\n\n## Usage\n\n## Usage\n\n"


@pytest.mark.parametrize("name", ["page.md", "-"])
def test_links_to_headings_of_the_same_file_pass(check, name):
    text = f"{HEADINGS}[a](#install-it) [b](#whats-new) [c](#usage) [d](#usage-1)\n"

    assert check(text, name) == (0, "")


@pytest.mark.parametrize("other", ["other.md", "other.markdown", "OTHER.MD"])
def test_links_to_headings_of_another_file_pass(folder, check, other):
    (folder / other).write_text(HEADINGS, encoding="utf-8")
    links = [f"[a]({other}#{part})" for part in ("install-it", "whats-new", "usage", "usage-1")]

    assert check(" ".join(links)) == (0, "")
    assert check(f"[a]({other}#usage-2)") == (1, f"page.md:1: {other}#usage-2: heading not found\n")


@pytest.mark.parametrize("part", ["", "top"])
def test_the_top_of_a_page_always_passes(folder, check, part):
    (folder / "other.md").write_text("", encoding="utf-8")

    assert check(f"[a](#{part}) [b](other.md#{part})\n") == (0, "")


def test_the_part_on_a_file_that_is_not_markdown_is_not_checked(folder, check):
    (folder / "cli.py").write_text("# Title\n", encoding="utf-8")
    (folder / "docs").mkdir()
    (folder / "folder.md").mkdir()

    assert check("[a](cli.py#L10) [b](docs#x) [c](docs/#x) [d](folder.md#x)\n") == (0, "")


def test_a_linked_file_that_is_not_utf_8_is_not_checked(folder, check):
    (folder / "other.md").write_bytes("# Café\n".encode("latin-1"))

    assert check("[a](other.md#missing) [b](#missing)\n") == (
        1,
        "page.md:1: #missing: heading not found\n",
    )


def test_a_linked_file_that_cannot_be_read_is_not_checked(folder, check, monkeypatch):
    (folder / "other.md").write_text("# Title\n", encoding="utf-8")
    path_class = type(folder)
    read_text = path_class.read_text

    def read(path, *args, **kwargs):
        if path.name == "other.md":
            raise PermissionError
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(path_class, "read_text", read)

    assert check("[a](other.md#missing)\n") == (0, "")


# How a heading becomes an anchor.


@pytest.mark.parametrize(
    ("heading", "anchor"),
    [
        ("## Install it", "install-it"),
        ("## What's new?", "whats-new"),
        ("## Q & A", "q--a"),
        ("## Q &amp; A", "q--a"),
        ("## A  B", "a--b"),
        ("## The `--count` option", "the---count-option"),
        ("## `snake_case` and `_private_`", "snake_case-and-_private_"),
        ("## `` a`b ``", "ab"),
        ("## *One* **two** ~~three~~ ***four***", "one-two-three-four"),
        ("## _One_ __two__ ___three___ (_four_)", "one-two-three-four"),
        ("## snake_case_name and _x", "snake_case_name-and-_x"),
        (r"## \_One\_ \*two\*", "_one_-two"),
        ("## See [the _docs_](docs_(1).md 'T')", "see-the-docs"),
        ("## [`a[0]`](x.md)", "a0"),
        ("## [1.0][v1] and [2.0][none]\n\n[v1]: https://example.com", "10-and-20none"),
        ("## Logo ![the logo](logo.png)here", "logo-here"),
        ("## ![icon](icon.png) Title", "-title"),
        ("## [![badge](b.svg)](x.md)Build", "build"),
        ("## <b>Bold</b> text<br>", "bold-text"),
        ("## <https://a.example/_b_>", "httpsaexample_b_"),
        ("## Title<!-- note -->", "title"),
        ("## 🚀 Start", "-start"),
        ("## हिन्दी", "हिन्दी"),
        ("## 日本語 ٣", "日本語-٣"),
    ],
)
def test_the_anchor_of_a_heading(found, heading, anchor):
    assert found(heading, [anchor]) == [anchor]


def test_percent_encoding_is_decoded_and_case_counts(found):
    anchors = ["caf%C3%A9", "café", "Café", "caf"]

    assert found("## Café", anchors) == ["caf%C3%A9", "café"]


def test_a_repeated_anchor_gets_the_next_free_number(found):
    text = "# Usage\n# Usage 1\n# Usage\n# usage!\n"
    anchors = ["usage", "usage-1", "usage-2", "usage-3", "usage-4", "usage-1-1"]

    assert found(text, anchors) == ["usage", "usage-1", "usage-2", "usage-3"]


# What is a heading.


@pytest.mark.parametrize(
    "text",
    [
        "# Title",
        "###### Title",
        "   # Title",
        "#   Title",
        "## Title ##",
        "## Title #####  ",
        "Title\n=====",
        "Title\n---",
        "Title\n-",
        "  Title\n   ===  ",
        "Text\n\nTitle\n---",
        "Text\n# Title\nText",
        "\ufeff# Title",
        "<!-- note -->\n# Title",
        "<!-- note -->\nTitle\n---",
        # A comment that is never closed is no comment.
        "<!-- note\n\n# Title",
    ],
)
def test_a_line_that_is_a_heading(found, text):
    assert found(text, ["title"]) == ["title"]


def test_lines_of_standard_input_can_end_as_on_windows(check):
    text = "One\n---\n\n## Two ##\n\n```\n# Three\n```\n[a](#one) [b](#two) [c](#three)\n"

    assert check(text.replace("\n", "\r\n"), "-") == (1, "-:9: #three: heading not found\n")


@pytest.mark.parametrize(
    "text",
    [
        "Title",
        "#Title",
        "####### Title",
        "    # Title",
        r"\# Title",
        "Title\n\n---",
        "Title\n-=-",
        "- Title\n---",
        "> Title\n---",
        "<!-- note --> # Title",
        "```\n# Title\n```",
        "```sh\n# Title\n```",
        "~~~\n# Title\n~~~",
        "```\nTitle\n---\n```",
        "   ```\n# Title\n   ```",
        # Not closed by a shorter fence, one of the other character, or one with text after it.
        "````\n```\n# Title\n````",
        "```\n~~~\n# Title\n```",
        "```\n``` x\n# Title\n```",
        # Not closed at all.
        "```\n\n# Title",
        "- ```\n  # Title\n  ```",
        "<!-- # Title -->",
        "<!--\n# Title\n-->",
        "<!--\nTitle\n---\n-->",
        "Text <!--\n\n# Title\n\n--> text",
        # A fence in a comment starts no block, so the second comment is one.
        "<!--\n```\n-->\n<!--\n# Title\n-->",
    ],
)
def test_a_line_that_is_not_a_heading(found, text):
    assert found(text, ["title"]) == []


@pytest.mark.parametrize(
    "before",
    [
        "```html\n<!--\n```",
        "~~~\n<!-- a\n~~~~",
        "<!--\n```\n-->",
        "<!-- ~~~ -->",
        "> ```\n> <!--\n> ```",
        "> ```\n> not closed\n",
        "- ```\n  <!--\n  ```",
        "1.  Text\n\n    ```\n    <!--\n    ```",
        "Text\n\n    <!--\n",
        "Text `<!--` text",
        r"Text \<!-- text",
        '[a](https://example.com "<!--")',
        "Text ``` text ``` text",
    ],
)
def test_what_does_not_hide_the_headings_after_it(found, before):
    # The `-->` closes the `<!--`, if that is taken for the start of a comment.
    assert found(f"{before}\n\n# Title\n\n-->\n", ["title"]) == ["title"]


# The `id` and `name` of HTML tags.


@pytest.mark.parametrize(
    "tag",
    [
        '<a id="Set_up.1"></a>',
        '<a name="Set_up.1"></a>',
        "<a id='Set_up.1'></a>",
        "<a id=Set_up.1></a>",
        '<A\n  class="x"\n  ID = "Set_up.1"\n/>',
        '## <a name="Set_up.1"></a>Title',
        'Text <img src="a.png" id="Set_up.1"> text',
    ],
)
def test_the_id_or_name_of_a_tag_is_a_target_as_written(found, tag):
    assert found(tag, ["Set_up.1", "set_up1", "set_up.1"]) == ["Set_up.1"]


@pytest.mark.parametrize(
    "text",
    [
        '`<a id="setup"></a>`',
        '```\n<a id="setup"></a>\n```',
        'Text\n\n    <a id="setup"></a>',
        '<!-- <a id="setup"></a> -->',
        '<a data-id="setup"></a>',
        "<a title=\"id='setup'\"></a>",
        r'\<a id="setup">',
        'id="setup"',
    ],
)
def test_what_is_not_the_id_of_a_tag(found, text):
    assert found(text, ["setup"]) == []


def test_an_id_does_not_take_the_anchor_of_a_heading(found):
    text = '<a id="usage"></a>\n\n## Usage\n\n## Usage'

    assert found(text, ["usage", "usage-1", "usage-2"]) == ["usage", "usage-1"]
