from linkcheck.cli import main


def test_lists_the_links_of_a_file(tmp_path, capsys):
    page = tmp_path / "page.md"
    page.write_text("See [a](https://example.com/a) and [b](docs/b.md).\n", encoding="utf-8")

    assert main([str(page)]) == 0

    assert capsys.readouterr().out == f"{page}: https://example.com/a\n{page}: docs/b.md\n"
