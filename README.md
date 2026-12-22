# linkcheck

[![CI](https://github.com/eoin-james-factory-lab/linkcheck/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eoin-james-factory-lab/linkcheck/actions/workflows/ci.yml)

A small Python command that checks the links in markdown files. It is at its start: today it lists a file's inline links; checking them comes next.

This is the demo repo of [Agent Factory](https://github.com/eoin-james-factory-lab/agent-factory), which works on it through pull requests.

## Use

```sh
uv run linkcheck README.md
uv run linkcheck --version  # print the installed version
```

## Develop

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```
