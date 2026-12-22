from importlib.metadata import version

import pytest

from linkcheck.cli import main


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
