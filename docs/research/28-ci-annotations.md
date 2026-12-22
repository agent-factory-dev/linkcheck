# What linkcheck should print for CI annotations on pull requests

## Question

What should `linkcheck` print so that, when it runs in GitHub Actions on a pull request, each failure message shows on the affected line in the diff?

## Answer

Print one GitHub workflow command per failure, on standard output, when the user passes a new option `--format github`:

```text
::error title=linkcheck,file=docs/guide.md,line=12::docs/guide.md:12: broken link: missing.md
```

- This needs no extra workflow step and no token permission, so it also suits pull requests from forks.
- The exit code stays as it is without the option.
- GitHub keeps only the first 10 errors of a step as annotations. The rest are still in the step's log, so linkcheck should add one `::notice` that says so.
- Before linkcheck can fill in `line=`, `find_links` must return where each link is. Today it returns only the targets.

**How this was checked.** Everything here comes from reading docs and source on 2026-12-22. Nothing was run on a live pull request. The source files were read on their default branch through a page reader, so they are cited by function name, not line number.

## 1. The four ways

| | What the tool prints or writes | What the workflow needs besides | Pull requests from forks |
|---|---|---|---|
| **Workflow command** | A line `::error file=…,line=…::message` ([docs][wc]) | Nothing: the runner reads the step's output | Yes, by inference: no token is involved. reviewdog falls back to these commands on forks, because the token there cannot write to the Checks API ([README][reviewdog]) |
| **Problem matcher** | Ordinary text that a regular expression can match | A matcher JSON file, and an earlier step that prints `::add-matcher::path.json` ([commands][tk-commands], [matchers][tk-matchers]) | Yes, by the same inference |
| **SARIF upload** | A SARIF 2.1.0 file ([docs][sarif]) | An upload step (`github/codeql-action/upload-sarif`) and `security-events: write`; in private repos also `actions: read` and `contents: read` ([docs][sarif-upload]). Private repos need a GitHub Code Security license ([docs][about-cs]) | Yes on the `pull_request` event, according to the docs; see below |
| **Checks API** | HTTP requests that create or update a check run with `annotations` ([docs][checks]) | A token with `checks: write` ([guide][checks-guide]). Only GitHub Apps can write checks ([docs][checks]); GitHub Actions counts as one ([docs][status-checks]) | No in public repos: the token is read-only |

**The token on forks.** For `pull_request` runs, "The `GITHUB_TOKEN` has read-only permissions in pull requests from forked repositories" ([docs][events]). A setting can send write tokens to fork runs, but it is "Available to private repositories only" ([docs][fork-settings]).

**SARIF on forks: sources disagree.**

- The official troubleshooting page says uploading usually needs `security-events: write`. "However, code scanning always allows the uploading of results when the `pull_request` event triggers the action run" ([docs][sarif-403]). That page is about Dependabot and does not mention forks.
- In a community discussion about public forks, a reply that appears to be from GitHub staff says the public upload API was changed to match the permissions of `upload-sarif` ([discussion 54013][d54013], not official documentation).
- Some projects still skip the upload on forks and say it cannot work, for example [fluentassertions #3389][fluent].

The docs carry more weight here, but no live fork run was found that proves it.

## 2. Limits

| Way | Maximum | Above the maximum |
|---|---|---|
| **Workflow command** and **problem matcher** | 10 warnings and 10 errors per step: official ([REST docs][checks]). 10 notices per step, 50 annotations per job, and 50 per run that users do not create: stated in the [toolkit docs][tk-matchers] but not found on docs.github.com, so **not officially documented there** | The runner does not record the 11th error of a step as an annotation, but still writes it to the log ([`AddIssue`][runner-ec]). Users report that the page does not say anything is hidden ([discussion 68471][d68471]) |
| **SARIF** | Per file: 10 MB gzipped, 20 runs. Per run: 25,000 results ([docs][sarif]) | Only the top 5,000 results are kept, by severity. A file over a maximum is rejected ([docs][sarif], [REST docs][sarif-rest]). No source found for how many alerts one pull request shows |
| **Checks API** | 50 annotations per request ([docs][checks]) | Send more update requests; each one appends ([docs][checks]). No total is stated. One user reports almost 1,000 ([discussion 26680][d26680], not officially documented) |

More about the runner's limits:

- The counts are kept per type: errors, warnings and notices each have their own 10 ([`AddIssue`][runner-ec]). They are kept in the order printed, so the first 10 win.
- What GitHub does above 50 per job is not stated in any source found.
- The runner cuts a message at 4,096 characters ([`_maxIssueMessageLength`][runner-ec]). The Checks API allows 64 KB per message and 255 characters per title ([docs][checks]).
- When a script step exits with a non-zero code, the runner adds its own error, "Process completed with exit code …" ([`ScriptHandler`][runner-script]). It comes last, so it takes a place only if fewer than 10 errors came before it.
- The current [Actions limits page][limits] does not mention annotations.

### When the line is not part of the diff

- **Workflow commands, matchers, Checks API.** The docs say annotations are visible "in the Checks and Files changed tab of the pull request" ([docs][checks]) and do not cover lines outside the diff. Users report a section "Unchanged files with check annotations" for files the pull request does not touch ([discussion 8379][d8379], [toolkit issue 457][tk457]; not officially documented). For an unchanged line in a changed file, no source was found.
- **SARIF.** The alert is left out of the pull request's check results unless "All the lines of code identified by the alert exist in the pull request diff" ([docs][sarif]).

This matters for linkcheck: deleting `b.md` breaks links in files the pull request does not touch. Workflow commands can still report those, while code scanning would leave them out of the pull request.

## 3. How the output must be written

### Workflow commands

- **Shape:** `::error file={name},line={line},endLine={endLine},title={title}::{message}` ([docs][wc]).
- **Required fields:** none of the properties. The docs give `.github` as the default for `file` and `1` for `line` and `endLine` ([docs][wc]). The runner source differs: with no file and no line it sends no path and uses the line number in the step's log, and a missing end line becomes the start line ([`ToAnnotation`][runner-issue]). An empty message gives no annotation.
- **Paths:** relative to the repo root.
  - The runner shortens an absolute path inside the workspace to a relative one, and leaves any other path as it is ([`IssueCommandExtension`][runner-acm], [`MakeRelative`][runner-ioutil]).
  - So a path relative to a step's `working-directory` would point at the wrong place. pytest's plugin has a setting, `PYTEST_RUN_PATH`, for this same problem ([README][pytest-gha]).
  - The runner does not check that the file exists.
- **Escaping:** the docs page does not describe it; the source of `@actions/core` does ([`command.ts`][tk-command-ts]). Replace `%` first:

  | Character | In the message | In a property value |
  |---|---|---|
  | `%` | `%25` | `%25` |
  | carriage return | `%0D` | `%0D` |
  | line feed | `%0A` | `%0A` |
  | `:` | as is | `%3A` |
  | `,` | as is | `%2C` |

  The runner undoes the same list ([`ActionCommand.cs`][runner-ac]). This matters here because link targets often contain `%`, as in `my%20page.md`.
- **Position in the output:** each command is on its own line. Leading spaces are allowed ([`TryParseV2`][runner-ac]).
- **Standard output or standard error:** the docs name only `stdout` ([docs][wc]). The runner passes both streams through the same handling ([`ScriptHandler`][runner-script], [`OutputManager`][runner-om]), so standard error works in today's source but is not promised. Use standard output.

### The others

- **Problem matcher.** `owner` and `regexp` are required, and one pattern must set `message` ([docs][tk-matchers]). A relative path is resolved from the workspace, or from `fromPath` if that is set. If the file does not exist or is not in the repo, the file is dropped from the annotation ([docs][tk-matchers], [design record][adr]). There is no escaping. Both streams are read ([`ScriptHandler`][runner-script]).
- **SARIF.** The docs mark `message.text`, a location with `artifactLocation.uri`, and a region with start and end line and column as required. They recommend a path relative to the repo root ([docs][sarif]). A result without a line has no documented form. SARIF is a JSON file, so JSON escaping applies and the output stream does not matter.
- **Checks API.** `path`, `start_line`, `end_line`, `annotation_level` and `message` are required. The docs show the path only by example, `assets/css/main.css` ([docs][checks]). It is JSON over HTTP, so the streams do not matter.

## 4. What other tools do

| Tool | Format | How it is switched on | The maximum |
|---|---|---|---|
| **ruff** | Workflow commands. Escapes as in section 3, repeats `path:line:column:` in the message, and leaves out `file` and `line` when there is no location ([source][ruff-src]) | `--output-format github`, the `output-format` setting ([docs][ruff-docs]) or `RUFF_OUTPUT_FORMAT` ([source][ruff-args]). The part of the docs read mentions no detection | Nothing about it in the renderer |
| **yamllint** | Workflow commands, printed without escaping ([source][yamllint-src]) | Detected: the default `auto` picks it when `GITHUB_ACTIONS` and `GITHUB_WORKFLOW` are set. `--format github` forces it ([docs][yamllint-docs]) | Nothing about it in the code read |
| **actionlint** | The user's choice: a `-format` template that prints `::error …`, or a problem matcher ([docs][actionlint]) | By option, or by a step that adds the matcher | Not mentioned in the parts read |
| **Biome** | Workflow commands. Prints nothing for a diagnostic without a file ([source][biome-src]) | `--reporter=github` ([docs][biome-docs]) | Has its own `--max-diagnostics`, 20 by default ([docs][biome-docs]) |
| **golangci-lint** | Plain text read by a problem matcher. Its action dropped the `github-actions` output format in v6 ([README][golangci]) | By `actions/setup-go`, or an option of the action | The README says "The number of annotations is limited" and links to the toolkit docs |
| **ESLint** | No GitHub format among its built-in formatters ([docs][eslint]). `actions/setup-node` adds matchers for its output ([source][setup-node]) | By using `actions/setup-node` | Not looked up |

mypy's docs list only `json` for `--output` and do not mention GitHub ([docs][mypy]).

In the pages and source files read, no tool tells the user that GitHub hid some annotations. The three tools with a built-in GitHub format differ in how it is switched on: yamllint detects GitHub Actions, ruff and Biome ask for an option.

## 5. Recommendation: workflow commands with `--format github`

### Switching it on

Add `--format {text,github}`, with `text` as the default.

```yaml
- run: uv run linkcheck --format github README.md docs/guide.md
```

Do not detect GitHub Actions. An option keeps the output the same everywhere until the user asks. With detection, linkcheck's own tests, which compare exact output (`tests/test_cli.py:137-159`), would also behave differently in this repo's CI, because `GITHUB_ACTIONS` is always `true` there ([docs][vars]). Detection can be added later as `--format auto`.

### Exact output

**A failure on a known line.** The words `broken link` are a proposal: linkcheck does not check links yet, so no such message exists.

```text
::error title=linkcheck,file=docs/guide.md,line=12::docs/guide.md:12: broken link: missing.md
```

**The same, with characters that need escaping.** The file is `docs/a,b.md`, the target `my%20page.md`:

```text
::error title=linkcheck,file=docs/a%2Cb.md,line=3::docs/a,b.md:3: broken link: my%2520page.md
```

**A failure without a line,** here `linkcheck --format github docs/gone.md`:

```text
::error title=linkcheck::docs/gone.md: no such file
```

It has no `file=`, because the file is not there to show a message on. By the runner source it then points to the step's log ([`ToAnnotation`][runner-issue]). It does not show in the diff.

**A failure in standard input** has a line but no file, so it also gets neither `file=` nor `line=`:

```text
::error title=linkcheck::-:3: broken link: missing.md
```

### Rules

1. **Fields.** Always `title=linkcheck`. Add `file` and `line` together or not at all. Leave out `col` and `endLine`: the line is enough to place the message.
2. **`file`.** Make the path absolute from the current folder, then relative to `GITHUB_WORKSPACE`, or to the current folder if that is not set. Write it with `/`. If the file is outside that folder, leave out `file` and `line`. `GITHUB_WORKSPACE` is the default place of the checkout ([docs][vars]); a checkout into a subfolder (`path:`) is not covered by this rule.
3. **Message.** Start it with the path as the user gave it, and the line if known. The log then says where the problem is, as with ruff.
4. **Escaping.** Use the table in section 3 for the message and for each property value.
5. **Stream.** Print commands on standard output, one per line.
6. **Normal output.** The list of links on standard output does not change. In `github` format a failure is printed only as a command, not also as `linkcheck: …: no such file` on standard error, because the runner already writes the message to the log. In `text` format nothing changes.
7. **Exit code.** The same in both formats: `0` without failures, `1` with at least one, `2` for wrong usage. Printing `::error` does not replace the exit code.

### More failures than GitHub shows

Print every failure, in the order found. If there are more than 10, print one more line at the end:

```text
::notice title=linkcheck::14 problems found. GitHub shows at most 10 of them as annotations; all 14 are in the log of this step.
```

It is a notice because notices have their own count of 10, so the ten errors before it do not push it out ([`AddIssue`][runner-ec]). An eleventh `::error` would be dropped. The limit of 50 per job can still hide it when other steps of the job print many annotations.

### Why not the others

- **Problem matcher:** every user would need a JSON file and an extra step, the same limits apply, and a regular expression has to keep matching our text.
- **SARIF:** needs an upload step, a write permission and, for private repos, a paid license. It hides alerts outside the diff, which are common for broken links, and has no documented form for a failure without a line.
- **Checks API:** has the best limits, but linkcheck would need a token and network calls to GitHub, and it does not work on forks of public repos. This repo's CI has only `contents: read` (`.github/workflows/ci.yml:8-9`).

## 6. What must change in linkcheck first

A missing file can be reported in the new format today, since it needs no line. A line needs these changes in `src/linkcheck/cli.py`:

1. **`find_links` must return positions.** It returns `list[str]` from `INLINE_LINK.findall` (lines 21-27). Use `finditer` and return the target and its line for each link.
2. **Comments must keep their length and line breaks.** Line 27 replaces each comment with one space, so every position after a comment is off, and so is every line after a comment that spans lines. Replace each character of a comment except `\n` with a space instead:

   ```python
   COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)
   ```

   This should find the same links as now: the text on both sides still cannot join, and `INLINE_LINK` accepts any run of white space where it accepts one space. That is from reading the patterns; it was not run.
3. **Count from the target, not from the match.** Link text can span lines, and the match can start at backslashes before the `[`. The line is `text.count("\n", 0, match.start(1)) + 1`.
4. **`main` must pass the line on.** It prints `<path>: <target>` for each link (lines 49-50). That output is fixed by tests and can stay.

Counting `\n` also works for Windows line endings: `read_text` turns `\r\n` into `\n`, and standard input, decoded from bytes (line 41), still has one `\n` per line.

## Not confirmed

- How GitHub shows each sample, and the notice after ten errors: not tried on a real pull request.
- Where a message lands on an unchanged line of a changed file.
- Whether the line can be off when the base branch has moved on. On `pull_request`, `GITHUB_SHA` is the merge commit, not the head of the branch ([docs][events]), so the file checked can differ from the one in the pull request. No source was found on how GitHub handles this for annotations.
- Whether a SARIF upload from a public fork works in practice (section 1).

## Follow-ups

1. **Return the line of each link from `find_links`.** Without it no message can be placed on a line of the diff.
2. **Add `--format github` and use it for missing files.** This brings the option, the escaping, the path rule, the notice above 10 failures and the README text. It can be built now, because a missing file needs no line.
3. **Report broken links with file and line in both formats.** This is what puts messages in the diff. It needs follow-ups 1 and 2, and the link check itself, which does not exist yet.
4. **Try the annotations on a real pull request, also from a fork.** The display rules above come from docs, source and user reports, and some are not documented at all.

[wc]: https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands
[events]: https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows
[vars]: https://docs.github.com/en/actions/reference/workflows-and-actions/variables
[limits]: https://docs.github.com/en/actions/reference/limits
[fork-settings]: https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository
[checks]: https://docs.github.com/en/rest/checks/runs
[checks-guide]: https://docs.github.com/en/rest/guides/using-the-rest-api-to-interact-with-checks
[status-checks]: https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/collaborating-on-repositories-with-code-quality-features/about-status-checks
[sarif]: https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/sarif-support-for-code-scanning
[sarif-upload]: https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/uploading-a-sarif-file-to-github
[sarif-rest]: https://docs.github.com/en/rest/code-scanning/code-scanning
[sarif-403]: https://docs.github.com/en/code-security/reference/code-scanning/troubleshoot-analysis-errors/resource-not-accessible
[about-cs]: https://docs.github.com/en/code-security/code-scanning/introduction-to-code-scanning/about-code-scanning
[tk-commands]: https://github.com/actions/toolkit/blob/main/docs/commands.md
[tk-matchers]: https://github.com/actions/toolkit/blob/main/docs/problem-matchers.md
[tk-command-ts]: https://github.com/actions/toolkit/blob/main/packages/core/src/command.ts
[tk457]: https://github.com/actions/toolkit/issues/457
[adr]: https://github.com/actions/runner/blob/main/docs/adrs/0276-problem-matchers.md
[runner-ec]: https://github.com/actions/runner/blob/main/src/Runner.Worker/ExecutionContext.cs
[runner-acm]: https://github.com/actions/runner/blob/main/src/Runner.Worker/ActionCommandManager.cs
[runner-ac]: https://github.com/actions/runner/blob/main/src/Runner.Common/ActionCommand.cs
[runner-om]: https://github.com/actions/runner/blob/main/src/Runner.Worker/Handlers/OutputManager.cs
[runner-script]: https://github.com/actions/runner/blob/main/src/Runner.Worker/Handlers/ScriptHandler.cs
[runner-issue]: https://github.com/actions/runner/blob/main/src/Sdk/RSWebApi/Contracts/IssueExtensions.cs
[runner-ioutil]: https://github.com/actions/runner/blob/main/src/Runner.Sdk/Util/IOUtil.cs
[d8379]: https://github.com/orgs/community/discussions/8379
[d26680]: https://github.com/orgs/community/discussions/26680
[d54013]: https://github.com/orgs/community/discussions/54013
[d68471]: https://github.com/orgs/community/discussions/68471
[fluent]: https://github.com/fluentassertions/fluentassertions/pull/3389
[reviewdog]: https://github.com/reviewdog/reviewdog/blob/master/README.md
[pytest-gha]: https://github.com/pytest-dev/pytest-github-actions-annotate-failures/blob/main/README.md
[ruff-src]: https://github.com/astral-sh/ruff/blob/main/crates/ruff_db/src/diagnostic/render/github.rs
[ruff-args]: https://github.com/astral-sh/ruff/blob/main/crates/ruff/src/args.rs
[ruff-docs]: https://docs.astral.sh/ruff/settings/#output-format
[yamllint-src]: https://github.com/adrienverge/yamllint/blob/master/yamllint/cli.py
[yamllint-docs]: https://yamllint.readthedocs.io/en/stable/integration.html
[actionlint]: https://github.com/rhysd/actionlint/blob/main/docs/usage.md
[biome-src]: https://github.com/biomejs/biome/blob/main/crates/biome_diagnostics/src/display_github.rs
[biome-docs]: https://biomejs.dev/reference/reporters/
[golangci]: https://github.com/golangci/golangci-lint-action/blob/main/README.md
[eslint]: https://eslint.org/docs/latest/use/formatters/
[setup-node]: https://github.com/actions/setup-node/blob/main/src/main.ts
[mypy]: https://mypy.readthedocs.io/en/stable/command_line.html
