"""The `linkcheck` command: list the inline links of markdown files."""

import argparse
import os
import re
import string
import sys
from importlib.metadata import version
from pathlib import Path
from typing import TextIO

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


def drop_comments(text: str) -> str:
    """The text with a space for each HTML comment; a `<!--` in a link's title starts none."""

    def replace(match: re.Match[str]) -> str:
        before_title, title = match.groups()
        # A space, not nothing: the text on both sides of a comment must not join into a link.
        return " " if title is None else re.sub(COMMENT, " ", before_title) + title

    # A `<!--` after the last `-->` is never closed. Stop at the first one: looking for the end of
    # each of them again from every `[` before it is very slow on a file with many of both.
    unclosed = text.find("<!--", text.rfind("-->") + 1)
    if unclosed == -1:
        unclosed = len(text)
    return TITLED_LINK_OR_COMMENT.sub(replace, text[:unclosed]) + text[unclosed:]


def find_links(text: str) -> list[str]:
    """The targets of the inline links (`[text](target "title")`, title optional), in order.

    Links in HTML comments are left out. A target is without the backslashes that escape in it.
    """
    escape = rf"\\([{re.escape(string.punctuation)}])"
    return [re.sub(escape, r"\1", target) for target in INLINE_LINK.findall(drop_comments(text))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('linkcheck')}")
    parser.add_argument(
        "--count", action="store_true", help="print how many links each file has, not the links"
    )
    parser.add_argument("files", nargs="+", help="markdown files to read; - reads standard input")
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


def print_links(args: argparse.Namespace) -> int:
    """Print the links of each file, or their number, and return the exit code."""
    status = 0
    for name in args.files:
        path = Path(name)
        try:
            if name == "-":
                # The bytes, not `sys.stdin.read()`: that decodes by locale, and files are UTF-8.
                text = sys.stdin.buffer.read().decode("utf-8")
            else:
                text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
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
        links = find_links(text)
        if args.count:
            print(f"{path}: {len(links)}")
            continue
        for link in links:
            print(f"{path}: {link}")
    return status
