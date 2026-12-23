"""The `linkcheck` command: report the relative links in markdown files that point to no file or
to no heading, and the web links that cannot be reached or answer with an error. Inline links
(`[text](address)`), reference-style links (`[text][id]`, `[id][]`, `[id]`) and bare web addresses
in angle brackets (`<https://example.com>`) are all read."""

import argparse
import json
import os
import re
import string
import sys
import tomllib
import unicodedata
from collections.abc import Callable, Iterator
from functools import cache, cached_property
from html.entities import html5
from importlib.metadata import version
from pathlib import Path
from threading import TIMEOUT_MAX
from typing import TextIO
from urllib.parse import unquote

from linkcheck.headings import find_anchors, normalize
from linkcheck.web import web_problem

# A link's optional title: "title", 'title' or (title); a backslash escapes a delimiter in it.
TITLE = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
# An odd number of backslashes before a `[` or `<` escapes it; pairs are escaped backslashes.
UNESCAPED = r"(?<!\\)(?:\\\\)*"
# A link's text; a backslash escapes a `]` in it. `[\s\S]`, not `.`: a backslash can end a line.
TEXT = r"(?:\\[\s\S]|[^\]\\])*"
# One character of a link's address; a backslash escapes an ASCII punctuation mark in it. Repeat it
# with a possessive `++`: it never goes back to read the backslash of an escaped `)` as itself.
ADDRESS_CHAR = rf"(?:\\[{re.escape(string.punctuation)}]|[^()\s])"
# How deep parentheses can nest in an address. `re` has no recursion, so there must be a limit;
# CommonMark asks for at least 3.
ADDRESS_DEPTH = 32


def address(char: str) -> str:
    """The pattern of a link's address: characters that match `char` and balanced parentheses.

    Every repeat is possessive, so many unclosed `(` are not tried again in other pairings.
    """
    pair = rf"\({char}*+\)"
    for _ in range(ADDRESS_DEPTH - 1):
        pair = rf"\((?:{char}|{pair})*+\)"
    return rf"(?:{char}|{pair})++"


# One character of an address in angle brackets, `<my file.md>`. Repeat it possessively too. As in
# Markdown, an unescaped `<` or a line break cannot stand in it.
BRACKETED_CHAR = rf"(?:\\[{re.escape(string.punctuation)}]|[^<>\r\n])"
# The address is the first group when it stands in angle brackets, else the second one. A plain
# address never starts with an unescaped `<`.
INLINE_LINK = (
    rf"{UNESCAPED}\[{TEXT}\]"
    rf"\(\s*(?:<({BRACKETED_CHAR}++)>|(?!<)({address(ADDRESS_CHAR)}))(?:\s+(?:{TITLE}))?\s*\)"
)
# A web address on its own, `<https://example.com>`. A backslash in it escapes nothing.
BARE_ADDRESS = rf"{UNESCAPED}<((?i:https?://)[^\s<>]+)>"
# One pattern, scanned once: an address in the text, target or title of an inline link is not found
# a second time. A bare address is the third group.
INLINE_LINK_OR_BARE_ADDRESS = re.compile(rf"{INLINE_LINK}|{BARE_ADDRESS}")
# The id of a reference-style link. No bracket in it, and none in the text before `[id]` either: in
# `[a [b] c][id]` the `[id]` is found on its own, with the same address.
ID = r"(?:\\[\s\S]|[^\[\]\\])+"
# `[text][id]`, `[id][]` or `[id]`; it is a link only when the id has a definition.
REFERENCE_LINK = re.compile(rf"{UNESCAPED}\[({ID})\](?:\[({ID})?\])?")
# A line `[id]: address "title"`, title optional. `[^id]` is a footnote. A `)` is a normal character
# in the address: no parentheses stand around it here. `<address>` is not supported.
DEFINITION = re.compile(rf" {{0,3}}\[(?!\s*[\]^])({ID})\]:\s*(?!<)(\S++)(?:\s+(?:{TITLE}))?\s*")
LINE = re.compile(r"^.+", re.MULTILINE)
# An HTML comment, over any number of lines; one that is never closed does not match.
# `<!-->` and `<!--->` are whole comments too.
COMMENT = rf"{UNESCAPED}<!--(?:-?>|[\s\S]*?-->)"
GAP = rf"(?:\s|{COMMENT})"
# A link up to its title, then the title. Comments can stand anywhere in the link but in its title,
# and a `]` or `)` in a comment does not count. The possessive `*+` and `++` keep a comment whole:
# they never go back into it to read it as text. The brackets of `<>` can be empty here: that is no
# address to list, but its title is still a title.
TITLED_LINK = (
    rf"({UNESCAPED}\[(?:{COMMENT}|\\[\s\S]|[^\]\\])*+\]"
    rf"\({GAP}*+(?:<{BRACKETED_CHAR}*+>|(?!<){address(rf'(?:(?!{COMMENT}){ADDRESS_CHAR})')}){GAP}++)"
    rf"({TITLE})(?={GAP}*+\))"
)
TITLED_LINK_OR_COMMENT = re.compile(rf"{TITLED_LINK}|{COMMENT}")
# A backslash escape or a character reference (`&amp;`, `&#38;`, `&#x26;`) in an address. One
# pattern for both: an escaped `&` starts no reference, and a decoded backslash escapes nothing.
ESCAPE_OR_REFERENCE = re.compile(
    rf"\\([{re.escape(string.punctuation)}])"
    r"|(&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]*);)"
)
# The Unicode categories of control characters, line and paragraph separators, and surrogates. A
# reference to one stays as written: the output has one line for each link, and is UTF-8.
NOT_DECODED = ("Cc", "Zl", "Zp", "Cs")
# The start of an address that is not a relative path: a scheme (`https:`, `mailto:`) or a `/`.
NOT_RELATIVE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|/")
WEB_LINK = re.compile(r"https?:", re.IGNORECASE)
# How long to wait in each web request, in seconds, when neither `--timeout` nor the file says it.
DEFAULT_TIMEOUT = 10
# The file in the current folder whose `[tool.linkcheck]` table has the project's default options.
CONFIG_FILE = "pyproject.toml"


def drop_comments(text: str) -> str:
    """The text with a space for each character of an HTML comment, except its line breaks.

    So everything else keeps its position and its line. A `<!--` in a link's title starts no
    comment.
    """

    def blank(comment: re.Match[str]) -> str:
        # Spaces, not nothing: the text on both sides of a comment must not join into a link.
        return re.sub(r"[^\n]", " ", comment[0])

    def replace(match: re.Match[str]) -> str:
        before_title, title = match.groups()
        return blank(match) if title is None else re.sub(COMMENT, blank, before_title) + title

    # A `<!--` after the last `-->` is never closed. Stop at the first one: looking for the end of
    # each of them again from every `[` before it is very slow on a file with many of both.
    unclosed = text.find("<!--", text.rfind("-->") + 1)
    if unclosed == -1:
        unclosed = len(text)
    return TITLED_LINK_OR_COMMENT.sub(replace, text[:unclosed]) + text[unclosed:]


def decode_reference(reference: str) -> str:
    """What a character reference stands for, or the reference itself when it is not decoded."""
    name = reference[1:]
    if name.startswith("#"):
        digits = name[1:-1]
        code = int(digits[1:], 16) if digits[0] in "xX" else int(digits)
        decoded = chr(code) if code <= sys.maxunicode else reference
    else:
        decoded = html5.get(name, reference)
    if any(unicodedata.category(char) in NOT_DECODED for char in decoded):
        return reference
    return decoded


def unescape_address(written: str) -> str:
    """The address without the backslashes that escape in it, its character references decoded."""

    def replace(match: re.Match[str]) -> str:
        escaped, reference = match.groups()
        return decode_reference(reference) if escaped is None else escaped

    return ESCAPE_OR_REFERENCE.sub(replace, written)


def find_definitions(text: str) -> tuple[dict[str, str], list[tuple[int, int]]]:
    """The address of each defined id, as it is written, and the spans of the definition lines."""
    addresses: dict[str, str] = {}
    spans = []
    for line in LINE.finditer(text):
        definition = DEFINITION.fullmatch(line[0])
        if definition:
            # The first definition of an id wins.
            addresses.setdefault(normalize(definition[1]), definition[2])
            spans.append(line.span())
    return addresses, spans


def find_links(text: str) -> list[tuple[str, int]]:
    """The targets of all links, in the order of the text.

    Inline links are `[text](target "title")`, title optional. Reference-style links are
    `[text][id]`, `[id][]` and `[id]`, with a line `[id]: target "title"` anywhere in the text.
    They count where they are used, not where the id is defined. Bare web addresses in angle
    brackets, `<http://...>` and `<https://...>`, are links too, except inside another link.

    Each target comes with a line, counted from 1: the one that the target of an inline link or a
    bare address starts on, or that the id in a reference-style link starts on. Links in HTML
    comments are left out. A target is without the backslashes that escape in it, and its character
    references are decoded; a bare address is kept as it is written.
    """
    text = drop_comments(text)
    addresses, taken = find_definitions(text)
    # The place of each link, and its target.
    found = []
    # The start, end, place and target of what a bare address can overlap, and of bare addresses.
    # A definition is no link: it has no target.
    overlapping: list[tuple[int, int, int, str | None]] = [
        (start, end, start, None) for start, end in taken
    ]
    for match in INLINE_LINK_OR_BARE_ADDRESS.finditer(text):
        if match[3] is not None:
            overlapping.append((*match.span(), match.start(3), match[3]))
            continue
        # The start of the target, not of the match: the text of a link can span lines.
        group = 2 if match[1] is None else 1
        found.append((match.start(group), unescape_address(match[group])))
        taken.append(match.span())
    # Reference-style links stand between the inline links and the definitions, never in them.
    position = 0
    for start, end in [*sorted(taken), (len(text), len(text))]:
        for match in REFERENCE_LINK.finditer(text, position, start):
            # In `[text][id](a.md)` the link is `[id](a.md)`, and `[text]` is plain text.
            only_text = match.end() == match.end(1) + 1
            if only_text and match.end() == start and text.startswith("[", start):
                continue
            # With no id in the second brackets, the first ones have it.
            group = 2 if match[2] and match[2].strip() else 1
            target = addresses.get(normalize(match[group]))
            if target is not None:
                place = match.start(group)
                overlapping.append((*match.span(), place, unescape_address(target)))
        position = max(position, end)
    # Of those that overlap, only the one that starts first counts.
    position = 0
    for start, end, place, target in sorted(overlapping, key=lambda item: item[0]):
        if start < position:
            continue
        position = end
        if target is not None:
            found.append((place, target))
    links = []
    line = 1
    counted = 0
    for start, target in sorted(found):
        # Count on from the link before, not from the top of the text again.
        line += text.count("\n", counted, start)
        counted = start
        links.append((target, line))
    return links


def linked_path(link: str, folder: Path) -> str | None:
    """The path that a relative link in `folder` points to, or None for the page itself."""
    # Cut before decoding: a `%23` or `%3F` is a part of the file name.
    path = unquote(link.partition("#")[0].partition("?")[0])
    # The `./` keeps a path that starts with an escaped `/` in the folder.
    return os.path.join(folder, f"./{path}") if path else None


def is_markdown(path: str) -> bool:
    """Whether a path is a file with the name of a markdown file."""
    # A folder can have such a name too.
    return path.lower().endswith((".md", ".markdown")) and os.path.isfile(path)


def read_anchors(path: str) -> set[str] | None:
    """The anchors in a markdown file, or None when it cannot be read."""
    try:
        return find_anchors(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


class Page:
    """A markdown text whose relative links are looked up from `folder`.

    `check_web` gets a web address without its `#part`, and says why it is broken, or None.
    """

    def __init__(
        self,
        text: str,
        folder: Path,
        read_anchors: Callable[[str], set[str] | None],
        check_web: Callable[[str], str | None],
    ) -> None:
        self.text = text
        self.folder = folder
        self.read_anchors = read_anchors
        self.check_web = check_web

    @cached_property
    def anchors(self) -> set[str]:
        return find_anchors(self.text)

    def find_problem(self, link: str, offline: bool) -> str | None:
        """Why a link in the page is broken, or None when it is not."""
        if WEB_LINK.match(link):
            return None if offline else self.check_web(link.partition("#")[0])
        if NOT_RELATIVE.match(link):
            return None
        path = linked_path(link, self.folder)
        # `os.path.exists`, not `Path.exists`: on Python 3.12 that can raise for an address that
        # cannot be a file name.
        if path is not None and not os.path.exists(path):
            return "file not found"
        part = unquote(link.partition("#")[2])
        # Browsers go to the top of the page for these.
        if part in ("", "top"):
            return None
        if path is None:
            anchors = self.anchors
        elif is_markdown(path):
            # The real path: `a.md`, `./a.md` and `../docs/a.md` can be the same file.
            anchors = self.read_anchors(os.path.realpath(path))
        else:
            return None
        return None if anchors is None or part in anchors else "heading not found"


def ignore_pattern(written: str) -> re.Pattern[str]:
    """The regular expression for an `--ignore` pattern; it is for `fullmatch`.

    `*` stands for any text and every other character for itself. Not `fnmatch`: that gives `?` and
    `[` a meaning too, and a `?` is common in web addresses.
    """
    return re.compile(".*".join(map(re.escape, written.split("*"))), re.DOTALL)


def timeout_seconds(written: str) -> float:
    """The number of seconds for `--timeout`."""
    try:
        seconds = float(written)
    except ValueError:
        seconds = 0
    # False for `nan` too. Above the maximum, which `inf` is, a socket raises OverflowError.
    if not 0 < seconds <= TIMEOUT_MAX:
        raise argparse.ArgumentTypeError(
            f"must be a number of seconds greater than 0 and at most {TIMEOUT_MAX:.0f}: {written!r}"
        )
    return seconds


def read_config() -> tuple[list[re.Pattern[str]], float]:
    """The ignore patterns and the timeout from the config file, or the built-in defaults.

    Raises ValueError, with a message for the user, for a file or a table that is refused.
    """
    try:
        with open(CONFIG_FILE, "rb") as file:
            tool = tomllib.load(file).get("tool")
    except FileNotFoundError:
        tool = None
    except OSError as error:
        raise ValueError(f"{CONFIG_FILE}: cannot be read: {error.strerror}") from error
    except UnicodeDecodeError as error:
        raise ValueError(f"{CONFIG_FILE}: not valid UTF-8") from error
    except ValueError as error:
        # Not only TOMLDecodeError: a number with too many digits is a plain ValueError.
        raise ValueError(f"{CONFIG_FILE}: not valid TOML: {error}") from error
    table = tool.get("linkcheck", {}) if isinstance(tool, dict) else {}
    if not isinstance(table, dict):
        raise ValueError(f"{CONFIG_FILE}: tool.linkcheck: must be a table")
    for key in table:
        if key not in ("ignore", "timeout"):
            raise ValueError(f"{CONFIG_FILE}: unknown key in tool.linkcheck: {key!r}")
    ignore = table.get("ignore", [])
    if not isinstance(ignore, list) or not all(isinstance(item, str) for item in ignore):
        raise ValueError(f"{CONFIG_FILE}: tool.linkcheck.ignore: must be a list of strings")
    timeout = table.get("timeout", DEFAULT_TIMEOUT)
    # `True` and `False` are of type `int` too.
    if isinstance(timeout, bool) or not isinstance(timeout, int | float):
        raise ValueError(f"{CONFIG_FILE}: tool.linkcheck.timeout: must be a number of seconds")
    try:
        # As text, as from the command line: `float` raises OverflowError for a very large `int`.
        # `str` raises ValueError for an even larger one, which can be written in hexadecimal.
        seconds = timeout_seconds(str(timeout))
    except (argparse.ArgumentTypeError, ValueError) as error:
        raise ValueError(f"{CONFIG_FILE}: tool.linkcheck.timeout: {error}") from error
    return [ignore_pattern(item) for item in ignore], seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('linkcheck')}")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--list", action="store_true", help="print every link and check none")
    output.add_argument(
        "--count", action="store_true", help="print how many links each file has, not the links"
    )
    parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="how to print the broken links: text is one line for each, json is one JSON list for "
        "all files; json cannot be used with --list or --count (default: %(default)s)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="make no web request: skip http and https links, still check files and headings",
    )
    parser.add_argument(
        "--timeout",
        type=timeout_seconds,
        # None, not the built-in default: the option beats the config file with that value too.
        default=None,
        metavar="SECONDS",
        help="how long to wait in each web request, more than 0, decimals allowed "
        f"(default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--ignore",
        action="append",
        type=ignore_pattern,
        default=[],
        metavar="PATTERN",
        help="skip links whose whole address matches the pattern, in which * stands for any text, "
        "also with a / in it; can be repeated; quote it, so that the shell does not expand the *",
    )
    parser.add_argument(
        "files",
        nargs="+",
        help="markdown files to read, and folders to read the .md and .markdown files in, also "
        "in subfolders except dot folders and node_modules; - reads standard input",
    )
    args = parser.parse_args(argv)
    if args.format == "json" and (args.list or args.count):
        # The JSON is a list of broken links, and these two look for none.
        option = "--list" if args.list else "--count"
        parser.error(f"argument --format: json not allowed with argument {option}")
    # After the arguments are parsed, so that `--help` and `--version` work with a bad file.
    try:
        ignore, timeout = read_config()
    except ValueError as error:
        parser.error(str(error))
    args.ignore = ignore + args.ignore
    if args.timeout is None:
        args.timeout = timeout
    try:
        status = print_links(args)
        # Flush here: when Python does it at exit, a closed pipe can no longer be caught.
        # `print`, not `sys.stdout.flush()`: `sys.stdout` is None when it is closed at the start.
        print(end="", flush=True)
    except BrokenPipeError:
        # The reader of stdout is gone; `print_links` handles a closed stderr itself.
        send_to_devnull(sys.stdout)
        return 1
    return status


def send_to_devnull(stream: TextIO) -> None:
    """Drop what is written to a stream whose reader is gone, so its flush at exit cannot fail."""
    with open(os.devnull, "wb") as devnull:
        os.dup2(devnull.fileno(), stream.fileno())


def print_error(message: str) -> None:
    """Print a message to stderr, or drop it when the reader of stderr is gone."""
    try:
        print(f"linkcheck: {message}", file=sys.stderr)
    except BrokenPipeError:
        # With stderr closed at the start, `sys.stderr` is None and `print` used stdout.
        if sys.stderr is None:
            raise
        # Only the messages have no reader; the links of the other files are still wanted.
        send_to_devnull(sys.stderr)


def markdown_files(folder: Path) -> list[Path]:
    """The markdown files in a folder and its subfolders, sorted by path."""
    found = []
    # `os.walk` does not follow symlinks to subfolders, so a loop of them does no harm.
    for parent, subfolders, files in os.walk(folder):
        # Changed in place: `os.walk` goes into the subfolders that are left in its list.
        subfolders[:] = [
            name for name in subfolders if not name.startswith(".") and name != "node_modules"
        ]
        found += [Path(parent, name) for name in files if name.endswith((".md", ".markdown"))]
    return sorted(found)


def expand_folders(names: list[str]) -> Iterator[str]:
    """The names in order, with the markdown files of a folder in place of its name."""
    for name in names:
        if name != "-" and os.path.isdir(name):
            yield from map(str, markdown_files(Path(name)))
        else:
            yield name


def print_links(args: argparse.Namespace) -> int:
    """Print the broken links of each file, or all links or their number; return the exit code."""
    status = 0
    # The broken links of all files, for `--format json`.
    broken: list[dict[str, str | int]] = []
    # Many links can point to headings of one file: keep the anchors found at each real path.
    read_anchors_once = cache(read_anchors)
    # Request each web address once. The cache is made here, so that it ends with the run.
    check_web_once = cache(lambda address: web_problem(address, args.timeout))
    already_read: set[str] = set()
    for name in expand_folders(args.files):
        path = Path(name)
        # Standard input is no file: it has no place, and is read each time it is named.
        place = None if name == "-" else os.path.abspath(path)
        if place in already_read:
            continue
        try:
            if name == "-":
                # The bytes, not `sys.stdin.read()`: that decodes by locale, and files are UTF-8.
                text = sys.stdin.buffer.read().decode("utf-8")
            else:
                text = path.read_text(encoding="utf-8")
        except (FileNotFoundError, IsADirectoryError):
            # Only an empty name is still a folder here: `Path("")` is the current one.
            # `name`, not `path`: Path normalizes, and the message shows the path as given.
            print_error(f"{name}: no such file")
            status = 1
            continue
        except (OSError, UnicodeDecodeError) as error:
            # In text format the links found so far are printed already. The JSON list is printed at
            # the end, so stopping here would lose them.
            if args.format != "json":
                raise
            reason = error.strerror if isinstance(error, OSError) else "not valid UTF-8"
            print_error(f"{name}: cannot be read: {reason}")
            status = 1
            continue
        if place is not None:
            already_read.add(place)
        links = find_links(text)
        if args.count:
            print(f"{path}: {len(links)}")
            continue
        # For `-` the parent is `.`, the current folder.
        page = Page(text, path.parent, read_anchors_once, check_web_once)
        for link, line in links:
            if any(pattern.fullmatch(link) for pattern in args.ignore):
                continue
            if args.list:
                print(f"{path}:{line}: {link}")
                continue
            problem = page.find_problem(link, args.offline)
            if problem is None:
                continue
            status = 1
            if args.format == "json":
                broken.append({"file": str(path), "line": line, "link": link, "reason": problem})
            else:
                print(f"{path}:{line}: {link}: {problem}")
    if args.format == "json":
        try:
            print(json.dumps(broken), flush=True)
        except BrokenPipeError:
            # Even `[]` is output, unlike in text format: a run without a broken link must still
            # end with 0 when the reader of stdout is gone.
            send_to_devnull(sys.stdout)
    return status
