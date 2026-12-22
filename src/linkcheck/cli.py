"""The `linkcheck` command: list the inline links of markdown files."""

import argparse
import re
import sys
from importlib.metadata import version
from pathlib import Path

# A link's optional title: "title", 'title' or (title); a backslash escapes a delimiter in it.
TITLE = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
# An odd number of backslashes before the `[` escapes it; pairs are escaped backslashes.
UNESCAPED = r"(?<!\\)(?:\\\\)*"
# A link's text; a backslash escapes a `]` in it. `[\s\S]`, not `.`: a backslash can end a line.
TEXT = r"(?:\\[\s\S]|[^\]\\])*"
INLINE_LINK = re.compile(rf"{UNESCAPED}\[{TEXT}\]\(\s*([^)\s]+)(?:\s+(?:{TITLE}))?\s*\)")
# An HTML comment, over any number of lines; one that is never closed does not match.
# `<!-->` and `<!--->` are whole comments too.
COMMENT = re.compile(rf"{UNESCAPED}<!--(?:-?>|.*?-->)", re.DOTALL)


def find_links(text: str) -> list[str]:
    """The targets of the inline links (`[text](target "title")`, title optional), in order.

    Links in HTML comments are left out.
    """
    # A space, not nothing: the text on both sides of a comment must not join into a link.
    return INLINE_LINK.findall(COMMENT.sub(" ", text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('linkcheck')}")
    parser.add_argument("files", nargs="+", help="markdown files to read; - reads standard input")
    args = parser.parse_args(argv)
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
            print(f"linkcheck: {name}: no such file", file=sys.stderr)
            status = 1
            continue
        for link in find_links(text):
            print(f"{path}: {link}")
    return status
