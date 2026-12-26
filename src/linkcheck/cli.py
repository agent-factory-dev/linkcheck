"""The `linkcheck` command: report the relative links in markdown files that point to no file or
to no heading, and the web links that cannot be reached or answer with an error. Inline links
(`[text](address)`), reference-style links (`[text][id]`, `[id][]`, `[id]`) and bare web addresses
in angle brackets (`<https://example.com>`) are all read, and so are pictures (`![text](address)`)
and the link around a picture (`[![text](address)](address)`)."""

import argparse
import json
import os
import re
import string
import sys
import tomllib
import unicodedata
from collections import deque
from collections.abc import Callable, Iterator
from functools import cache, cached_property
from html.entities import html5
from importlib.metadata import version
from pathlib import Path
from threading import TIMEOUT_MAX
from typing import NamedTuple, TextIO
from urllib.parse import unquote

from linkcheck.headings import find_anchors, normalize
from linkcheck.web import web_problem

# A link's optional title: "title", 'title' or (title); a backslash escapes a delimiter in it.
TITLE = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
# An odd number of backslashes before a `[` or `<` escapes it; pairs are escaped backslashes.
UNESCAPED = r"(?<!\\)(?:\\\\)*"
# An unescaped `[`, and the text after it, up to a `]`. A backslash escapes a `]` in the text.
# `[\s\S]`, not `.`: a backslash can end a line.
OPENING = re.compile(rf"{UNESCAPED}\[")
TEXT = re.compile(r"(?:\\[\s\S]|[^\]\\])*+")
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
# What follows the text of an inline link: `(address "title")`. The address is the first group when
# it stands in angle brackets, else the second one. A plain address never starts with an unescaped
# `<`.
INLINE_TARGET = (
    rf"\(\s*(?:<({BRACKETED_CHAR}++)>|(?!<)({address(ADDRESS_CHAR)}))(?:\s+(?:{TITLE}))?\s*\)"
)
TARGET = re.compile(INLINE_TARGET)
# A web address on its own, `<https://example.com>`. A backslash in it escapes nothing.
BARE_ADDRESS = re.compile(rf"{UNESCAPED}<((?i:https?://)[^\s<>]+)>")
# The id of a reference-style link. No bracket in it, and none in the text before `[id]` either: in
# `[a [b] c][id]` the `[id]` is found on its own, with the same address.
ID = r"(?:\\[\s\S]|[^\[\]\\])+"
# `[text][id]`, `[id][]` or `[id]`; it is a link only when the id has a definition.
REFERENCE_LINK = re.compile(rf"{UNESCAPED}\[({ID})\](?:\[({ID})?\])?")
# A line `[id]: address "title"`, title optional. `[^id]` is a footnote. The address is the second
# group when it stands in angle brackets, else the third one. In a plain address a `)` is a normal
# character: no parentheses stand around it here.
DEFINITION = re.compile(
    rf" {{0,3}}\[(?!\s*[\]^])({ID})\]:\s*(?:<({BRACKETED_CHAR}++)>|(?!<)(\S++))"
    rf"(?:\s+(?:{TITLE}))?\s*"
)
LINE = re.compile(r"^.+", re.MULTILINE)


def alt_text(char: str) -> str:
    """The pattern of the text of a picture: characters that match `char`, and pairs of brackets."""
    return rf"(?:{char}|\[(?:{char})*+\])*+"


def link_with_picture(char: str, target: str) -> str:
    """The pattern of a link from its `[` to the end of its text, when a picture stands in that.

    `char` matches a character of the text that is no bracket, `target` what follows the text of an
    inline link. Brackets stand in the text only in pairs, and no pair is an inline link: a link
    cannot stand in another one. So the search stops at the first `[` that is never closed, and many
    of them do not make it slow. The `[` of a picture, after an unescaped `!`, starts no link.
    """
    pair = rf"\[(?:{char})*+\](?!{target})"
    # `target` is not tried twice at one place: that takes long when no `(` in a file is closed.
    picture = rf"!\[{alt_text(char)}\](?:{target}|{pair}|(?!\[))"
    return (
        rf"{UNESCAPED}(?<!(?<!\\)!)\[(?:(?!!\[)(?:{char}|{pair}))*+(?=!\[)"
        rf"(?:{picture}|{pair}|{char})*+"
    )


# A character of a text that is no bracket. An escaped bracket is none.
NO_BRACKET = r"\\[\s\S]|[^\[\]\\]"
LINK_WITH_PICTURE = re.compile(rf"{link_with_picture(NO_BRACKET, INLINE_TARGET)}(?=\][(\[])")
# In the text of such a link: a picture, with its target (`inline`) or in the reference style, or
# another reference-style link. Escapes match too, so that an escaped `!` or `[` starts none.
PICTURE_OR_REFERENCE = re.compile(
    rf"\\[\s\S]|(?P<picture>!)\[(?P<alt>{alt_text(NO_BRACKET)})\]"
    rf"(?:(?P<inline>{INLINE_TARGET})|\[(?P<picture_id>{ID})?\])?"
    rf"|\[(?P<text>{ID})\](?:\[(?P<id>{ID})?\])?"
)
# The id after the text of a reference-style link.
LABEL = re.compile(rf"\[({ID})\]")
# An HTML comment, over any number of lines; one that is never closed does not match.
# `<!-->` and `<!--->` are whole comments too.
COMMENT = rf"{UNESCAPED}<!--(?:-?>|[\s\S]*?-->)"
GAP = rf"(?:\s|{COMMENT})"
# The target of a link up to its title. Comments can stand anywhere in a link but in its title, and
# a `]` or `)` in a comment does not count. The possessive `*+` and `++` keep a comment whole: they
# never go back into it to read it as text. The brackets of `<>` can be empty here: that is no
# address to list, but its title is still a title.
COMMENTED_ADDRESS = (
    rf"\({GAP}*+(?:<{BRACKETED_CHAR}*+>|(?!<){address(rf'(?:(?!{COMMENT}){ADDRESS_CHAR})')})"
)
COMMENTED_TARGET = rf"{COMMENTED_ADDRESS}(?:{GAP}++(?:{TITLE}))?{GAP}*+\)"
BEFORE_TITLE = rf"\]{COMMENTED_ADDRESS}{GAP}++"
TITLE_AT_END = rf"(?:{TITLE})(?={GAP}*+\))"
# In this order: a link with a picture in its text and with a title; the `[` and the text of any
# other link, with the rest up to the end of the title if it has one; a comment. The second one
# matches without a title too, so that a text is not read again from each `[` in it.
TITLED_LINK_OR_COMMENT = re.compile(
    rf"(?P<around>{link_with_picture(rf'{COMMENT}|{NO_BRACKET}', COMMENTED_TARGET)}{BEFORE_TITLE})"
    rf"(?P<around_title>{TITLE_AT_END})"
    rf"|(?P<text>{UNESCAPED}\[(?:{COMMENT}|\\[\s\S]|[^\]\\])*+)"
    rf"(?:(?P<before_title>{BEFORE_TITLE})(?P<title>{TITLE_AT_END}))?"
    rf"|{COMMENT}"
)
# A character reference (`&amp;`, `&#38;`, `&#x26;`) in an address.
REFERENCE = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]*);")
# A backslash escape or a character reference in the address of a link that is not bare. One
# pattern for both: an escaped `&` starts no reference, and a decoded backslash escapes nothing.
ESCAPE_OR_REFERENCE = re.compile(rf"\\([{re.escape(string.punctuation)}])|({REFERENCE.pattern})")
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
        if match["around"] is not None:
            # The pictures in the text can have titles too.
            return TITLED_LINK_OR_COMMENT.sub(replace, match["around"]) + match["around_title"]
        if match["text"] is not None:
            before_title = match["text"] + (match["before_title"] or "")
            return re.sub(COMMENT, blank, before_title) + (match["title"] or "")
        return blank(match)

    # A `<!--` after the last `-->` is never closed. Stop at the first one: looking for the end of
    # each of them again from every `[` before it is very slow on a file with many of both.
    unclosed = text.find("<!--", text.rfind("-->") + 1)
    if unclosed == -1:
        unclosed = len(text)
    if "<!--" not in text[:unclosed]:
        return text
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


def decode_bare_address(written: str) -> str:
    """The bare address with its character references decoded; a backslash in it is kept."""
    return REFERENCE.sub(lambda match: decode_reference(match[0]), written)


def find_definitions(text: str) -> tuple[dict[str, str], list[tuple[int, int]]]:
    """The address of each defined id, as it is written, and the spans of the definition lines."""
    addresses: dict[str, str] = {}
    spans = []
    for line in LINE.finditer(text):
        definition = DEFINITION.fullmatch(line[0])
        if definition:
            # The first definition of an id wins.
            addresses.setdefault(normalize(definition[1]), definition[2] or definition[3])
            spans.append(line.span())
    return addresses, spans


def read_target(target: re.Match[str]) -> tuple[int, str]:
    """The place and the address of a match of `TARGET`."""
    group = 2 if target[1] is None else 1
    return target.start(group), unescape_address(target[group])


class LinkWithPicture(NamedTuple):
    """A link with one or more pictures in its text."""

    start: int
    # For a link that ends in `[id]`, the start of that: it is found as a link of its own.
    end: int
    # The place and the address of the link and of each picture, when they are inline.
    found: list[tuple[int, str]]
    # The spans in it that hold no reference-style link or picture.
    taken: list[tuple[int, int]]


def find_link_with_picture(
    text: str, position: int, addresses: dict[str, str]
) -> LinkWithPicture | None:
    """The first link from `position` on that has a picture in its text."""

    def is_defined(id_text: str, label: str | None) -> bool:
        # With no id in the second brackets, the first ones have it.
        return normalize(label if label and label.strip() else id_text) in addresses

    while match := LINK_WITH_PICTURE.search(text, position):
        # When this is no link after all, one can still start at a later bracket.
        position = match.start() + 1
        end = match.end() + 1
        found = []
        taken = []
        target = TARGET.match(text, end)
        if target is None:
            label = LABEL.match(text, end)
            # In `[text][id](a.md)` the link is `[id](a.md)`.
            if not label or not is_defined(label[1], None) or TARGET.match(text, label.end()):
                continue
        has_picture = has_link = False
        for part in PICTURE_OR_REFERENCE.finditer(text, match.start(), match.end()):
            if part["inline"] is not None:
                found.append(read_target(TARGET.match(text, part.start("inline"))))
                taken.append(part.span())
                has_picture = True
            elif part["picture"] is not None:
                has_picture |= is_defined(part["alt"], part["picture_id"])
            elif part["text"] is not None:
                has_link |= is_defined(part["text"], part["id"])
        # With a link in the text, the brackets around it are plain text.
        if has_link or not has_picture:
            continue
        if target is not None:
            found.append(read_target(target))
            taken.append((match.end(), target.end()))
            end = target.end()
        return LinkWithPicture(match.start(), end, found, taken)
    return None


def find_inline_links(
    text: str, addresses: dict[str, str]
) -> tuple[list[tuple[int, str]], list[tuple[int, int]], list[re.Match[str]]]:
    """The inline links, as places and addresses, the spans they take, and the bare addresses.

    The text is read once, from left to right: an address in the text, target or title of an inline
    link is not found a second time, except that of a picture in the text.
    """
    found = []
    taken = []
    bare = []
    waiting = deque(BARE_ADDRESS.finditer(text))
    position = 0

    def read_bare_addresses(end: int) -> None:
        """Take the bare addresses that start before `end`, but not in a link that is read."""
        nonlocal position
        while waiting and waiting[0].start() < end:
            match = waiting.popleft()
            if match.start() >= position:
                bare.append(match)
                position = match.end()

    around = find_link_with_picture(text, 0, addresses)
    while opening := OPENING.search(text, position):
        start = opening.start()
        read_bare_addresses(start)
        if position > start:
            # The bracket is a part of a bare address.
            continue
        text_end = TEXT.match(text, opening.end()).end()
        if around and around.start < start:
            around = find_link_with_picture(text, start, addresses)
        if around and around.start < text_end:
            # Any bracket between `start` and this link is never closed.
            read_bare_addresses(around.start)
            if position <= around.start:
                found += around.found
                taken += around.taken
                position = around.end
        elif target := TARGET.match(text, text_end + 1):
            found.append(read_target(target))
            taken.append((start, target.end()))
            position = target.end()
        else:
            # No link starts at this bracket, nor at any other one before the `]`.
            read_bare_addresses(text_end)
            position = max(position, text_end)
    read_bare_addresses(len(text))
    return found, taken, bare


def find_links(text: str) -> list[tuple[str, int]]:
    """The targets of all links, in the order of the text.

    Inline links are `[text](target "title")`, title optional. Reference-style links are
    `[text][id]`, `[id][]` and `[id]`, with a line `[id]: target "title"` anywhere in the text.
    They count where they are used, not where the id is defined. A picture, `![text](target)` or
    `![text][id]`, is a link too, and so is the link around it: `[![text](target)](target)`. Bare
    web addresses in angle brackets, `<http://...>` and `<https://...>`, are links too, except
    inside another link.

    Each target comes with a line, counted from 1: the one that the target of an inline link or a
    bare address starts on, or that the id in a reference-style link starts on. Links in HTML
    comments are left out. A target is without the backslashes that escape in it, and its character
    references are decoded; in a bare address no backslash escapes, so each one is kept.
    """
    text = drop_comments(text)
    addresses, definitions = find_definitions(text)
    # The place of each link, and its target.
    found, taken, bare = find_inline_links(text, addresses)
    taken += definitions
    # The start, end, place and target of what a bare address can overlap, and of bare addresses.
    # A definition is no link: it has no target.
    overlapping: list[tuple[int, int, int, str | None]] = [
        (start, end, start, None) for start, end in definitions
    ]
    overlapping += [
        (*match.span(), match.start(1), decode_bare_address(match[1])) for match in bare
    ]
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


def is_checked(link: str, offline: bool) -> bool:
    """Whether a link is of a kind that is checked: a relative one, or a web link if not offline."""
    if WEB_LINK.match(link):
        return not offline
    return NOT_RELATIVE.match(link) is None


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

    def find_problem(self, link: str) -> str | None:
        """Why a link for which `is_checked` is true is broken, or None when it is not."""
        if WEB_LINK.match(link):
            return self.check_web(link.partition("#")[0])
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
        choices=["text", "json", "github"],
        default="text",
        help="how to print the broken links: text is one line for each, json is one JSON list for "
        "all files, github is one GitHub workflow command for each, which GitHub Actions shows on "
        "its line in a pull request; json and github cannot be used with --list or --count "
        "(default: %(default)s)",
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
        "--quiet",
        action="store_true",
        help="leave out the last line on standard error, which says how many links were checked "
        "and how many of them are broken: 12 links checked, 2 broken; --list and --count never "
        "print it",
    )
    parser.add_argument(
        "files",
        nargs="+",
        help="markdown files to read, and folders to read the .md and .markdown files in, also "
        "in subfolders except dot folders and node_modules; - reads standard input",
    )
    args = parser.parse_args(argv)
    if args.format != "text" and (args.list or args.count):
        # The other formats are for broken links, and these two look for none.
        option = "--list" if args.list else "--count"
        parser.error(f"argument --format: {args.format} not allowed with argument {option}")
    # After the arguments are parsed, so that `--help` and `--version` work with a bad file.
    try:
        ignore, timeout = read_config()
    except ValueError as error:
        parser.error(str(error))
    args.ignore = ignore + args.ignore
    if args.timeout is None:
        args.timeout = timeout
    try:
        return print_links(args)
    except BrokenPipeError:
        # The reader of stdout is gone; `print_links` handles a closed stderr itself.
        send_to_devnull(sys.stdout)
        return 1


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


def print_summary(checked: int, broken: int) -> None:
    """Print how many links were checked and are broken to stderr, or drop it when that fails."""
    # Without a stderr, `print` would use stdout.
    if sys.stderr is None:
        return
    links = "link" if checked == 1 else "links"
    try:
        print(f"{checked} {links} checked, {broken} broken", file=sys.stderr)
    except OSError:
        # The reader is gone, or the disk is full: this line must not change the exit code.
        send_to_devnull(sys.stderr)


def workspace_path(path: Path) -> str | None:
    """The path of a file from the folder that GitHub reads paths from, or None when outside it.

    That is the folder in `GITHUB_WORKSPACE`, or the current one when that is not set or empty. For
    a symlink it is the path of the file that it points to.
    """
    root = os.path.realpath(os.environ.get("GITHUB_WORKSPACE") or os.curdir)
    # The real path, as for `root`: either can be named through a symlink. The file can be a symlink
    # itself: Git stores that as one line, so only the file it points to has the line of a link.
    file = Path(os.path.realpath(path))
    return file.relative_to(root).as_posix() if file.is_relative_to(root) else None


def github_command(message: str, file: str | None = None, line: int = 0) -> str:
    """The GitHub workflow command that shows an error, on a line of a file if one is given."""
    # `%` first: the others put a `%` in.
    message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if file is None:
        return f"::error title=linkcheck::{message}"
    file = file.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    file = file.replace(":", "%3A").replace(",", "%2C")
    return f"::error title=linkcheck,file={file},line={line}::{message}"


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
    """Print the broken links of each file, or all links or their number; return the exit code.

    After a check, the numbers of checked and broken links go to stderr.
    """
    status = 0
    checked_count = broken_count = 0
    # The broken links of all files, for `--format json`.
    broken: list[dict[str, str | int]] = []
    # Many links can point to headings of one file: keep the anchors found at each real path.
    read_anchors_once = cache(read_anchors)
    # Request each web address once. The cache is made here, so that it ends with the run.
    check_web_once = cache(lambda address: web_problem(address, args.timeout))
    already_read: set[str] = set()

    def print_unread(message: str) -> None:
        if args.format == "github":
            print(github_command(message))
        else:
            print_error(message)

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
            print_unread(f"{name}: no such file")
            status = 1
            continue
        except (OSError, UnicodeDecodeError) as error:
            reason = error.strerror if isinstance(error, OSError) else "not valid UTF-8"
            print_unread(f"{name}: cannot be read: {reason}")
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
            if not is_checked(link, args.offline):
                continue
            checked_count += 1
            problem = page.find_problem(link)
            if problem is None:
                continue
            broken_count += 1
            status = 1
            message = f"{path}:{line}: {link}: {problem}"
            if args.format == "json":
                broken.append({"file": str(path), "line": line, "link": link, "reason": problem})
            elif args.format == "github":
                file = None if place is None else workspace_path(path)
                print(github_command(message, file, line))
            else:
                print(message)
    if args.format == "json":
        try:
            print(json.dumps(broken), flush=True)
        except BrokenPipeError:
            # Even `[]` is output, unlike in text format: a run without a broken link must still
            # end with 0 when the reader of stdout is gone.
            send_to_devnull(sys.stdout)
            return status
    # Flush here: when Python does it at exit, a closed pipe can no longer be caught. And before the
    # summary, which is not printed when the reader of stdout is gone.
    # `print`, not `sys.stdout.flush()`: `sys.stdout` is None when it is closed at the start.
    print(end="", flush=True)
    if not (args.quiet or args.list or args.count):
        print_summary(checked_count, broken_count)
    return status
