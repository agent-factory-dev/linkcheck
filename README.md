# linkcheck

[![CI](https://github.com/eoin-james-factory-lab/linkcheck/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eoin-james-factory-lab/linkcheck/actions/workflows/ci.yml)

A small Python command that checks the links in markdown files. It is at its start: today it lists a file's inline links; checking them comes next.

This is the demo repo of [Agent Factory](https://github.com/eoin-james-factory-lab/agent-factory), which works on it through pull requests.

## Use

```sh
uv run linkcheck README.md
uv run linkcheck - < README.md  # read standard input
uv run linkcheck --count README.md  # print how many links it has
uv run linkcheck --version  # print the installed version
```

`-` reads markdown from standard input, and its links are listed with `-` as the file name: `-: b.md`. It can stand among file names and is read in its turn: `linkcheck page.md -` lists the links of `page.md` first, then those of standard input.

`--count` prints the number of links in place of the links: `page.md: 3`. Each file that is read gets one line, in the order given; a file without links is listed as `page.md: 0`.

## Develop

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```
