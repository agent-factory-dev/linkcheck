import io

import pytest

from linkcheck.cli import main


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The current folder of the test, empty at the start, in a run outside GitHub Actions."""
    # This repo's own CI sets the variable.
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    current = tmp_path / "repo"
    current.mkdir()
    monkeypatch.chdir(current)
    return current


@pytest.fixture
def github(capsys):
    """Run linkcheck in GitHub format; return the exit code and stdout. Stderr must be empty."""

    def run(*arguments):
        status = main(["--quiet", "--format", "github", *arguments])
        captured = capsys.readouterr()
        assert captured.err == ""
        return status, captured.out

    return run


def write(path, text="[a](missing.md)\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_each_broken_link_is_a_command_with_its_file_and_line(folder, monkeypatch, github):
    monkeypatch.setattr("linkcheck.cli.web_problem", lambda address, timeout: "404")
    write(
        folder / "docs" / "guide.md",
        "# Guide\n\n[ok](guide.md) [file](missing.md)\n[heading](#gone)\n\n"
        "[web](https://example.com/gone)\n",
    )
    write(folder / "page.md")

    assert github("page.md", "docs") == (
        1,
        "::error title=linkcheck,file=page.md,line=1::page.md:1: missing.md: file not found\n"
        "::error title=linkcheck,file=docs/guide.md,line=3::"
        "docs/guide.md:3: missing.md: file not found\n"
        "::error title=linkcheck,file=docs/guide.md,line=4::"
        "docs/guide.md:4: #gone: heading not found\n"
        "::error title=linkcheck,file=docs/guide.md,line=6::"
        "docs/guide.md:6: https://example.com/gone: 404\n",
    )


def test_the_messages_are_the_lines_of_the_text_format(folder, capsys, github):
    write(folder / "docs" / "a.md", "[a](x.md)\n[b](y.md?a=1&amp;b=2)\n")
    write(folder / "b.md")

    assert main(["docs", "./b.md"]) == 1
    lines = capsys.readouterr().out.splitlines()
    status, out = github("docs", "./b.md")

    assert status == 1
    assert [command.split("::", 2)[2] for command in out.splitlines()] == lines


def test_a_run_without_a_problem_prints_nothing(folder, github):
    write(folder / "page.md", "[a](page.md)\n")

    assert github("page.md") == (0, "")


def test_file_starts_at_the_workspace_and_the_message_does_not(folder, monkeypatch, github):
    monkeypatch.setenv("GITHUB_WORKSPACE", str(folder.parent))
    write(folder / "docs" / "guide.md")

    assert github("docs/guide.md") == (
        1,
        "::error title=linkcheck,file=repo/docs/guide.md,line=1::"
        "docs/guide.md:1: missing.md: file not found\n",
    )


@pytest.mark.parametrize("workspace", [None, ""])
def test_file_starts_at_the_current_folder_without_a_workspace(
    folder, monkeypatch, github, workspace
):
    if workspace is None:
        monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    else:
        monkeypatch.setenv("GITHUB_WORKSPACE", workspace)
    page = folder / "docs" / "guide.md"
    write(page)

    # The message keeps the path as given, here an absolute one.
    assert github(str(page)) == (
        1,
        "::error title=linkcheck,file=docs/guide.md,line=1::"
        f"{page}:1: missing.md: file not found\n",
    )


@pytest.mark.parametrize("workspace", [None, "repo"])
def test_a_file_outside_the_workspace_has_no_file_and_no_line(
    folder, monkeypatch, github, workspace
):
    if workspace is not None:
        monkeypatch.setenv("GITHUB_WORKSPACE", str(folder.parent / workspace))
    # The name of its folder starts with that of the workspace, but it is another folder.
    write(folder.parent / "repo-2" / "page.md")

    assert github("../repo-2/page.md") == (
        1,
        "::error title=linkcheck::../repo-2/page.md:1: missing.md: file not found\n",
    )


def test_a_workspace_named_through_a_symlink_is_the_same_folder(folder, monkeypatch, github):
    link = folder.parent / "link"
    link.symlink_to(folder, target_is_directory=True)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(link))
    write(folder / "page.md")

    assert github("page.md") == (
        1,
        "::error title=linkcheck,file=page.md,line=1::page.md:1: missing.md: file not found\n",
    )


@pytest.mark.parametrize(
    ("symlinks", "target"),
    [
        ({"AGENTS.md": "CLAUDE.md"}, "CLAUDE.md"),
        ({"AGENTS.md": "docs/CLAUDE.md"}, "docs/CLAUDE.md"),
        ({"AGENTS.md": "docs/link.md", "docs/link.md": "../CLAUDE.md"}, "CLAUDE.md"),
    ],
    ids=["same folder", "other folder", "other symlink"],
)
def test_a_broken_link_in_a_symlink_is_marked_in_the_file_it_points_to(
    folder, github, symlinks, target
):
    write(folder / target, "# Title\n\n[a](missing.md)\n")
    (folder / "docs").mkdir(exist_ok=True)
    for name, points_to in symlinks.items():
        (folder / name).symlink_to(points_to)

    assert github("AGENTS.md") == (
        1,
        f"::error title=linkcheck,file={target},line=3::AGENTS.md:3: missing.md: file not found\n",
    )


def test_a_symlink_to_a_file_outside_the_workspace_has_no_file_and_no_line(folder, github):
    write(folder.parent / "other" / "page.md")
    (folder / "link.md").symlink_to("../other/page.md")

    assert github("link.md") == (
        1,
        "::error title=linkcheck::link.md:1: missing.md: file not found\n",
    )


def test_a_symlink_outside_the_workspace_is_marked_in_its_file_in_the_workspace(folder, github):
    write(folder / "docs" / "page.md")
    (folder.parent / "link.md").symlink_to("repo/docs/page.md")

    assert github("../link.md") == (
        1,
        "::error title=linkcheck,file=docs/page.md,line=1::"
        "../link.md:1: missing.md: file not found\n",
    )


def test_a_link_broken_only_from_the_folder_of_the_symlink_is_marked_in_the_file(folder, github):
    write(folder / "README.md", "[ok](docs/real.md)\n")
    write(folder / "docs" / "real.md", "# Real\n")
    (folder / "docs" / "idx.md").symlink_to("../README.md")

    assert github("README.md", "docs/idx.md") == (
        1,
        "::error title=linkcheck,file=README.md,line=1::"
        "docs/idx.md:1: docs/real.md: file not found\n",
    )


@pytest.mark.parametrize(
    ("output_format", "out"),
    [
        ("text", "docs/link.md:3: missing.md: file not found\n"),
        (
            "json",
            '[{"file": "docs/link.md", "line": 3, "link": "missing.md", '
            '"reason": "file not found"}]\n',
        ),
    ],
)
def test_the_other_formats_name_a_symlink_as_given(folder, capsys, output_format, out):
    write(folder / "page.md", "# Title\n\n[a](missing.md)\n")
    (folder / "docs").mkdir()
    (folder / "docs" / "link.md").symlink_to("../page.md")

    status = main(["--format", output_format, "docs/link.md"])

    captured = capsys.readouterr()
    assert (status, captured.out, captured.err) == (1, out, "1 link checked, 1 broken\n")


@pytest.mark.parametrize(
    ("name", "in_file", "in_message"),
    [
        ("a,b.md", "a%2Cb.md", "a,b.md"),
        ("a:b.md", "a%3Ab.md", "a:b.md"),
        ("a%b.md", "a%25b.md", "a%25b.md"),
        # Not escaped twice, and not read as an escape.
        ("a%2Cb.md", "a%252Cb.md", "a%252Cb.md"),
        ("a\nb.md", "a%0Ab.md", "a%0Ab.md"),
        ("a\rb.md", "a%0Db.md", "a%0Db.md"),
    ],
)
def test_special_characters_are_escaped(folder, github, name, in_file, in_message):
    write(folder / "docs" / name, "[a](my%20page.md)\n")

    assert github(f"docs/{name}", f"gone/{name}") == (
        1,
        f"::error title=linkcheck,file=docs/{in_file},line=1::"
        f"docs/{in_message}:1: my%2520page.md: file not found\n"
        f"::error title=linkcheck::gone/{in_message}: no such file\n",
    )


def test_standard_input_has_no_file_and_no_line(folder, monkeypatch, github):
    text = b"\n\n[a](missing.md)\n"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text)))

    assert github("-") == (1, "::error title=linkcheck::-:3: missing.md: file not found\n")


def test_a_file_named_like_standard_input_has_a_file_and_a_line(folder, github):
    write(folder / "-")

    assert github("./-") == (
        1,
        "::error title=linkcheck,file=-,line=1::-:1: missing.md: file not found\n",
    )


def test_files_that_cannot_be_read_are_commands_in_their_turn(folder, monkeypatch, github):
    write(folder / "page.md")
    (folder / "bad.md").write_bytes(b"[b](b.md) \xff\n")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"\xff\n")))

    assert github("docs/gone.md", "page.md", "bad.md", "-") == (
        1,
        "::error title=linkcheck::docs/gone.md: no such file\n"
        "::error title=linkcheck,file=page.md,line=1::page.md:1: missing.md: file not found\n"
        "::error title=linkcheck::bad.md: cannot be read: not valid UTF-8\n"
        "::error title=linkcheck::-: cannot be read: not valid UTF-8\n",
    )


@pytest.mark.parametrize("option", ["--count", "--list"])
def test_github_with_count_or_list_is_a_usage_error(folder, capsys, option):
    write(folder / "page.md")

    with pytest.raises(SystemExit) as stop:
        main([option, "--format", "github", "page.md"])

    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"github not allowed with argument {option}" in captured.err
