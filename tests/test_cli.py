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
