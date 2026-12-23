"""The `linkcheck` command: report the relative links in markdown files that point to no file or
to no heading, and the web links that cannot be reached or answer with an error."""

import argparse
import os
import re
import string
import sys
import unicodedata
from collections.abc import Callable, Iterator
from functools import cache, cached_property
from html.entities import html5
from importlib.metadata import version
from pathlib import Path
from typing import TextIO
from urllib.parse import unquote

from linkcheck.headings import find_anchors
from linkcheck.web import web_problem

# A link's optional title: "title", 'title' or (title); a backslash escapes a delimiter in it.
TITLE = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
# An odd number of backslashes before the `[` escapes it; pairs are escaped backslashes.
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


INLINE_LINK = re.compile(
    rf"{UNESCAPED}\[{TEXT}\]\(\s*({address(ADDRESS_CHAR)})(?:\s+(?:{TITLE}))?\s*\)"
)
# An HTML comment, over any number of lines; one that is never closed does not match.
# `<!-->` and `<!--->` are whole comments too.
COMMENT = rf"{UNESCAPED}<!--(?:-?>|[\s\S]*?-->)"
GAP = rf"(?:\s|{COMMENT})"
# A link up to its title, then the title. Comments can stand anywhere in the link but in its title,
# and a `]` or `)` in a comment does not count. The possessive `*+` and `++` keep a comment whole:
# they never go back into it to read it as text.
TITLED_LINK = (
    rf"({UNESCAPED}\[(?:{COMMENT}|\\[\s\S]|[^\]\\])*+\]"
    rf"\({GAP}*+{address(rf'(?:(?!{COMMENT}){ADDRESS_CHAR})')}{GAP}++)"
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


def find_links(text: str) -> list[tuple[str, int]]:
    """The targets of the inline links (`[text](target "title")`, title optional), in order.

    Each comes with the line that it starts on, counted from 1. Links in HTML comments are left
    out. A target is without the backslashes that escape in it, and its character references are
    decoded.
    """

    def replace(match: re.Match[str]) -> str:
        escaped, reference = match.groups()
        return decode_reference(reference) if escaped is None else escaped

    text = drop_comments(text)
    links = []
    line = 1
    counted = 0
    for match in INLINE_LINK.finditer(text):
        # The start of the target, not of the match: the text of a link can span lines.
        start = match.start(1)
        # Count on from the link before, not from the top of the text again.
        line += text.count("\n", counted, start)
        counted = start
        links.append((ESCAPE_OR_REFERENCE.sub(replace, match[1]), line))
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
    """A markdown text whose relative links are looked up from `folder`."""

    def __init__(
        self, text: str, folder: Path, read_anchors: Callable[[str], set[str] | None]
    ) -> None:
        self.text = text
        self.folder = folder
        self.read_anchors = read_anchors

    @cached_property
    def anchors(self) -> set[str]:
        return find_anchors(self.text)

    def find_problem(self, link: str, offline: bool) -> str | None:
        """Why a link in the page is broken, or None when it is not."""
        if WEB_LINK.match(link):
            return None if offline else web_problem(link)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('linkcheck')}")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--list", action="store_true", help="print every link and check none")
    output.add_argument(
        "--count", action="store_true", help="print how many links each file has, not the links"
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="make no web request: skip http and https links, still check files and headings",
    )
    parser.add_argument(
        "files",
        nargs="+",
        help="markdown files to read, and folders to read the .md and .markdown files in, also "
        "in subfolders except dot folders and node_modules; - reads standard input",
    )
    args = parser.parse_args(argv)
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
    # Many links can point to headings of one file: keep the anchors found at each real path.
    read_anchors_once = cache(read_anchors)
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
            try:
                print(f"linkcheck: {name}: no such file", file=sys.stderr)
            except BrokenPipeError:
                # With stderr closed at the start, `sys.stderr` is None and `print` used stdout.
                if sys.stderr is None:
                    raise
                # Only the messages have no reader; the links of the other files are still wanted.
                send_to_devnull(sys.stderr)
            status = 1
            continue
        if place is not None:
            already_read.add(place)
        links = find_links(text)
        if args.count:
            print(f"{path}: {len(links)}")
            continue
        # For `-` the parent is `.`, the current folder.
        page = Page(text, path.parent, read_anchors_once)
        for link, line in links:
            if args.list:
                print(f"{path}:{line}: {link}")
                continue
            problem = page.find_problem(link, args.offline)
            if problem is not None:
                print(f"{path}:{line}: {link}: {problem}")
                status = 1
    return status
