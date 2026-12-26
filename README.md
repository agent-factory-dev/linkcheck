# linkcheck

[![CI](https://github.com/agent-factory-dev/linkcheck/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/agent-factory-dev/linkcheck/actions/workflows/ci.yml)

A small Python command that checks the links in markdown files. It looks up the file or folder that each relative link points to, and the heading if the link names one, requests each web link, and prints the links that are broken. It reads inline links and reference-style links: `[text][id]`, `[id][]` or `[id]`, with a line `[id]: address` elsewhere in the file. The address in that line can stand in angle brackets, which allows spaces in it: `[id]: <my file.md>`. It reads pictures too, and the link around a picture, inline or reference-style: in `[![CI][badge]][page]` it finds the address of the picture and that of the page behind it. It also finds bare web addresses in angle brackets, such as `<https://example.com>`. Character references in them are decoded, as in the other links: `&amp;`, `&#38;` and `&#x26;` are all read as `&`. A reference to a control character, such as `&#10;`, stays as it is written, and so does a backslash, which escapes nothing in a bare address.

This is the demo repo of [Agent Factory](https://github.com/agent-factory-dev/agent-factory), which works on it through pull requests.

## Use

```sh
uv run linkcheck README.md  # print the broken links
uv run linkcheck docs  # check every markdown file in a folder and its subfolders
uv run linkcheck --offline README.md  # check files and headings only, make no web request
uv run linkcheck --timeout 30 README.md  # wait up to 30 seconds in each web request, not 10
uv run linkcheck --ignore 'https://internal.example.com/*' README.md  # skip links that match
uv run linkcheck - < README.md  # read standard input
uv run linkcheck --format json README.md  # print the broken links as JSON
uv run linkcheck --format github README.md  # print them as annotations for GitHub Actions
uv run linkcheck --quiet README.md  # leave out the last line, with the number of links
uv run linkcheck --list README.md  # print every link, check none
uv run linkcheck --count README.md  # print how many links it has
uv run linkcheck --version  # print the installed version
```

Files and folders can be mixed, and are read in the order given. In a folder, every file whose name ends in `.md` or `.markdown` (lower case) is read, at any depth and sorted by path, and is shown with the folder in front: `docs/guide/a.md`. Subfolders whose name starts with a dot, subfolders named `node_modules` and symlinks to folders are skipped, but a folder that is itself named on the command line is always read: `linkcheck .github`. A file that is reached more than once, such as by its own name and in a folder, is read once, at its first place. In a folder without markdown files no link is checked.

A file that cannot be read, such as one that is not UTF-8, gets a message on standard error, and the other files are still read: `linkcheck: page.md: cannot be read: not valid UTF-8`. This is the same with `--format json`, `--list` and `--count`, and for standard input. Only `--format github` prints the message on standard output, as described below.

A link to a file or folder that does not exist gets one line, with the address that the markdown stands for (`&amp;` is read as `&`): `page.md:12: docs/missing.md: file not found`. The number is the link's line, counted from 1; when a link spans lines, it is the line on which the address starts. A reference-style link is reported where it is used, once for each use, with the line on which its id starts there. Links are looked up from the folder of the markdown file. A `#heading` or `?query` at the end is left out of the lookup of the file, and percent escapes are decoded: `docs/my%20file.md` is the file `docs/my file.md`.

Links to headings are checked too, in the page itself (`#install-it`) and in other markdown files (`other.md#install-it`; the name ends in `.md` or `.markdown`). A link to a heading that does not exist gets one line: `page.md:12: other.md#missing: heading not found`. Anchors are made as on GitHub: `## Install it` is `#install-it`, and the second of two `## Usage` is `#usage-1`. The `id` or `name` of an HTML tag, as in `<a id="setup"></a>`, is a valid target too, and `#top` always passes. The `#part` of a link to any other file is not checked.

A web link (`http:` or `https:`) is checked by requesting it. It is broken when the final answer, after any redirects, has status 400 or higher, and the status is printed: `page.md:12: https://example.com/gone: 404`. It is also broken when there is no usable answer, such as for an unknown host, a bad certificate, a malformed address or no answer in time; then a short reason is printed: `page.md:12: https://example.com/slow: timed out`. The request is a `HEAD`, followed by a `GET` if the server does not support `HEAD` (status 405 or 501). Each web address is requested once per run, however many links in the files lead to it; addresses that differ only in the `#part` count as one.

`--timeout SECONDS` sets how long linkcheck waits in each web request; the default is 10. The value is a number greater than 0, and decimals such as `0.5` are allowed. A link whose request takes too long is broken, with the reason `timed out`, and the links after it are still checked. The limit is for each wait, to connect or for data, and not for the whole request: a server that keeps sending data slowly can take longer. Each request gets the full time, also the `GET` after a `HEAD`.

`--offline` makes no web request: web links are skipped without a message, and the links to files and headings are still checked.

`--ignore PATTERN` skips every link whose address matches the pattern, such as pages behind a login: it is not checked, not printed (also not by `--list`) and does not affect the exit code. The option takes one pattern and can be repeated; a link that matches any of the patterns is skipped: `linkcheck --ignore 'https://internal.example.com/*' --ignore 'drafts/*' page.md`. Put the pattern in quotes, so that the shell does not expand the `*`.

In a pattern, `*` stands for any text, including none and including `/`. Every other character stands for itself, also `?` and `[`, and upper and lower case differ. The pattern must match the whole address, as `--list` prints it and with any `#part`: `docs` does not skip `docs/a.md`, and `docs/*` does.

Default options for a project can stand in a `[tool.linkcheck]` table in `pyproject.toml`, so that everyone, and CI, runs the same check:

```toml
[tool.linkcheck]
ignore = ["https://internal.example.com/*", "drafts/*"]
timeout = 5
```

Both keys are optional. `ignore` is a list of patterns, which mean the same as for `--ignore`; patterns given with `--ignore` are added to them. `timeout` is a number of seconds, as for `--timeout`; `--timeout` on the command line wins over it. Only the `pyproject.toml` in the current folder, the one linkcheck runs in, is read: not one in a folder above it or in the folder of a markdown file. An unknown key or a bad value in the table, or a `pyproject.toml` that is not valid TOML or not UTF-8, stops linkcheck with a message and exit code 2 before any markdown file is read, also when the command line gives the same option.

After a check, the last line on standard error says how many links were checked and how many of them are broken: `12 links checked, 2 broken`. So a run without a broken link looks different from one that found no links, for example in a wrong folder: `0 links checked, 0 broken`. The numbers are totals over all files and standard input, and a link that appears twice counts twice. A link that is skipped is not counted: one that matches an `--ignore` pattern, a web link with `--offline`, or one of a kind that is not checked, such as `mailto:`. A file that does not exist or cannot be read changes neither number. The line is the same in every `--format`. `--list` and `--count` check nothing and do not print it. It is not printed either when the reader of standard output has gone away before all is written, as in `linkcheck big.md | head -1`.

`--quiet` leaves out this line and nothing else: broken links, error messages and the exit code stay the same. With `--list` or `--count` it changes nothing.

Not checked are links with another scheme (`mailto:`), links that start with `/`, and the `#part` of web links.

`-` reads markdown from standard input. Its links are looked up from the current folder and printed with `-` as the file name: `-:12: b.md: file not found`. It can stand among file names and is read in its turn: `linkcheck page.md -` checks `page.md` first, then standard input.

`--format json` prints the broken links as JSON, for other programs to read. It is one list for all files, in the same order as the text lines, and `[]` when no link is broken:

```json
[{"file": "page.md", "line": 12, "link": "docs/missing.md", "reason": "file not found"}]
```

Each broken link has four keys: `file`, `line` (a number), `link` and `reason`, with the same values as in the text line. A file or folder to read that does not exist, or a file that cannot be read, such as one that is not UTF-8, is not in the list: its message goes to standard error, the exit code is 1, and the other files are still checked. `--format text` is the default. `--format json` cannot be used together with `--list` or `--count`.

`--format github` prints each broken link as a [workflow command](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands), so that in GitHub Actions the message is shown on the line of the link in a pull request. Each one is a line on standard output, in the same order as the text lines, and its message is the text line:

```text
::error title=linkcheck,file=docs/guide.md,line=12::docs/guide.md:12: missing.md: file not found
```

`file` is the path from the folder in the environment variable `GITHUB_WORKSPACE`, which GitHub Actions sets, or from the current folder if that is not set or empty. A broken link in a file outside that folder or in standard input has neither `file` nor `line`: `::error title=linkcheck::-:3: missing.md: file not found`. The same goes for a file or folder to read that does not exist and a file that cannot be read, whose messages are printed on standard output too, and not on standard error: `::error title=linkcheck::docs/gone.md: no such file`. In the message, `%` and line breaks are escaped as GitHub expects (`%25`, `%0D`, `%0A`), and in `file` also `:` and `,` (`%3A`, `%2C`).

A broken link in a file that is a symlink is marked in the file that the symlink points to, because the line of the link is there. If that file is outside the folder that paths start from, `file` and `line` are left out. The path at the start of the message is the one that was checked, here `AGENTS.md`, a symlink to `CLAUDE.md`: `::error title=linkcheck,file=CLAUDE.md,line=3::AGENTS.md:3: missing.md: file not found`. It is there because links are looked up from the folder of the symlink: a link can be broken from that folder and right from the file's own.

GitHub shows at most 10 errors for each step as annotations; all of them are in the log of the step. A run without a problem prints nothing on standard output, and the exit code is the same as in the text format. `--format github` cannot be used together with `--list` or `--count`.

`--list` prints every link and checks none, so it makes no web request: `page.md:12: docs/b.md`.

`--count` prints the number of links in place of the links and checks none: `page.md: 3`. Each file that is read gets one line, in the order given; a file without links is listed as `page.md: 0`. Links that match an `--ignore` pattern are counted too. It cannot be used together with `--list`.

The exit code is

- 0 when no link is broken; with `--list` and `--count`, when all files are read
- 1 when a link is broken, a file or folder to read does not exist or a file cannot be read; the other files are still read
- 2 when the command is used wrongly, such as with an unknown option, or when `pyproject.toml` or its `[tool.linkcheck]` table is not valid

## Develop

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```
