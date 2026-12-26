"""The last line of a check on stderr, `12 links checked, 2 broken`, and `--quiet`."""

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from linkcheck.cli import main

# The installed command, for tests that need a process with real pipes.
LINKCHECK = Path(sys.executable).parent / "linkcheck"

FORMATS = pytest.mark.parametrize("output_format", ["text", "json", "github"])


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The current folder of the test, with a good and a broken page, outside GitHub Actions."""
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "good.md", "[a](good.md)\n")
    write(tmp_path / "broken.md", "[a](gone.md)\n")
    return tmp_path


@pytest.fixture
def run(folder, capsys):
    """Run linkcheck; return the exit code, stdout and stderr."""

    def run_main(*arguments):
        status = main(list(arguments))
        captured = capsys.readouterr()
        return status, captured.out, captured.err

    return run_main


@pytest.fixture
def closed_pipe():
    """The writing end of a pipe whose reading end is closed."""
    read_end, write_end = os.pipe()
    os.close(read_end)
    yield write_end
    os.close(write_end)


def write(path, text):
    path.write_text(text, encoding="utf-8")


# The numbers.


def test_the_totals_are_over_all_files_and_standard_input(folder, monkeypatch, run):
    write(folder / "first.md", "# Title\n\n[a](good.md) [b](x.md) [b](x.md)\n[c](#title)\n")
    write(folder / "second.md", "[d](first.md#title) [e](first.md#gone)\n")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"[f](good.md) [g](y.md)\n")))

    status, out, err = run("first.md", "-", "second.md")

    assert status == 1
    assert len(out.splitlines()) == 4
    assert err == "8 links checked, 4 broken\n"


def test_a_run_without_links_prints_the_line_too(folder, run):
    write(folder / "page.md", "No links here.\n")
    (folder / "empty").mkdir()

    assert run("page.md", "empty") == (0, "", "0 links checked, 0 broken\n")


def test_web_links_are_counted_each_time_they_appear(folder, monkeypatch, run):
    # Requested once each, and still one link for each use.
    answers = {"https://example.com/ok": None, "https://example.com/gone": "404"}
    monkeypatch.setattr("linkcheck.cli.web_problem", lambda address, timeout: answers[address])
    ok, gone = answers
    write(folder / "page.md", f"[a]({ok}) [b]({gone}) [c]({gone}#part) <{ok}>\n")

    status, _, err = run("page.md")

    assert status == 1
    assert err == "4 links checked, 2 broken\n"


@pytest.mark.parametrize(
    ("options", "skipped"),
    [
        (["--ignore", "docs/*"], "docs/gone.md"),
        (["--offline"], "https://example.com/"),
        ([], "mailto:a@example.com"),
        ([], "/gone.md"),
    ],
)
def test_a_skipped_link_is_not_counted(folder, run, options, skipped):
    write(folder / "page.md", f"[a]({skipped}) [b](good.md) [c](gone.md)\n")

    status, _, err = run(*options, "page.md")

    assert status == 1
    assert err == "2 links checked, 1 broken\n"


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("", "0 links checked, 0 broken\n"),
        ("[a](gone.md)", "1 link checked, 1 broken\n"),
        ("[a](gone.md) [b](good.md)", "2 links checked, 1 broken\n"),
    ],
)
def test_only_one_link_is_singular(folder, run, text, line):
    write(folder / "page.md", text)

    assert run("page.md")[2] == line


@pytest.mark.parametrize("names", [["gone.md", "bad.md"], ["gone.md", "good.md", "bad.md"]])
def test_an_input_file_that_is_not_read_changes_neither_number(folder, run, names):
    (folder / "bad.md").write_bytes(b"[b](b.md) \xff\n")

    status, _, err = run(*names)

    assert status == 1
    assert err == (
        "linkcheck: gone.md: no such file\n"
        "linkcheck: bad.md: cannot be read: not valid UTF-8\n"
        + ("1 link checked, 0 broken\n" if "good.md" in names else "0 links checked, 0 broken\n")
    )


# Where it is printed, and `--quiet`.


@FORMATS
def test_the_line_is_on_stderr_in_every_format(run, output_format):
    arguments = ["--format", output_format, "broken.md", "good.md"]

    status, out, err = run(*arguments)

    assert err == "2 links checked, 1 broken\n"
    assert "gone.md" in out
    assert run("--quiet", *arguments) == (status, out, "")


@FORMATS
@pytest.mark.parametrize("names", [["good.md"], ["broken.md"], ["missing.md", "broken.md"]])
def test_quiet_leaves_out_only_the_line(run, output_format, names):
    arguments = ["--format", output_format, *names]

    status, out, err = run(*arguments)
    quiet_status, quiet_out, quiet_err = run("--quiet", *arguments)

    assert quiet_status == status == (0 if names == ["good.md"] else 1)
    assert quiet_out == out
    broken = 0 if names == ["good.md"] else 1
    assert err == f"{quiet_err}1 link checked, {broken} broken\n"
    if "missing.md" in names:
        # In the GitHub format the message is on stdout.
        assert "missing.md: no such file" in (out if output_format == "github" else quiet_err)


@pytest.mark.parametrize(
    ("option", "out"), [("--list", "broken.md:1: gone.md\n"), ("--count", "broken.md: 1\n")]
)
@pytest.mark.parametrize("quiet", [[], ["--quiet"]])
def test_list_and_count_print_no_line(run, option, out, quiet):
    assert run(option, *quiet, "broken.md") == (0, out, "")


def test_the_line_is_not_on_stdout_without_a_stderr(monkeypatch, run):
    monkeypatch.setattr("sys.stderr", None)

    status, out, _ = run("broken.md")

    assert (status, out) == (1, "broken.md:1: gone.md: file not found\n")


def test_help_describes_the_line_and_quiet(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "--quiet leave out the last line on standard error" in text
    assert "12 links checked, 2 broken" in text


# Without a reader.


@FORMATS
def test_no_line_when_the_reader_of_stdout_is_gone(folder, closed_pipe, output_format):
    result = subprocess.run(
        [LINKCHECK, "--format", output_format, "broken.md"],
        stdout=closed_pipe,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    )

    assert result.stderr == ""
    assert result.returncode == 1


@pytest.mark.parametrize(
    ("output_format", "line"),
    # JSON always writes a list. The others write nothing here, so they cannot notice the pipe.
    [
        ("text", "1 link checked, 0 broken\n"),
        ("json", ""),
        ("github", "1 link checked, 0 broken\n"),
    ],
)
def test_a_run_that_writes_nothing_to_a_closed_stdout_prints_the_line(
    folder, closed_pipe, output_format, line
):
    result = subprocess.run(
        [LINKCHECK, "--format", output_format, "good.md"],
        stdout=closed_pipe,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    )

    assert result.stderr == line
    assert result.returncode == 0


def test_no_line_when_the_reader_stops_in_the_middle_of_the_output(folder):
    # Far more output than a pipe holds: linkcheck is still writing when the pipe closes.
    write(folder / "page.md", "".join(f"[a](missing-{i}.md)\n" for i in range(20_000)))

    with subprocess.Popen(
        [LINKCHECK, "page.md"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8"
    ) as process:
        first_line = process.stdout.readline()
        process.stdout.close()
        errors = process.stderr.read()

    assert first_line == "page.md:1: missing-0.md: file not found\n"
    assert errors == ""
    assert process.returncode == 1


@pytest.mark.parametrize(("name", "status"), [("good.md", 0), ("broken.md", 1)])
def test_the_exit_code_is_the_same_when_the_reader_of_stderr_is_gone(
    folder, closed_pipe, name, status
):
    result = subprocess.run(
        [LINKCHECK, name], stdout=subprocess.PIPE, stderr=closed_pipe, encoding="utf-8"
    )

    assert result.returncode == status
    assert result.stdout == ("broken.md:1: gone.md: file not found\n" if status else "")


@pytest.mark.parametrize(("name", "status"), [("good.md", 0), ("broken.md", 1)])
def test_the_exit_code_is_the_same_when_stderr_cannot_be_written(folder, name, status):
    # Open for reading only: a write fails, but not with a broken pipe. So does a full disk.
    with open(os.devnull, "rb") as read_only:
        result = subprocess.run(
            [LINKCHECK, name], stdout=subprocess.PIPE, stderr=read_only, encoding="utf-8"
        )

    assert result.returncode == status
    assert result.stdout == ("broken.md:1: gone.md: file not found\n" if status else "")
