"""The `linkcheck` command: list the inline links of markdown files."""

import argparse
import re
from importlib.metadata import version
from pathlib import Path

# A link's optional title: "title", 'title' or (title); a backslash escapes a delimiter in it.
TITLE = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
# An odd number of backslashes before the `[` escapes it; pairs are escaped backslashes.
UNESCAPED = r"(?<!\\)(?:\\\\)*"
INLINE_LINK = re.compile(rf"{UNESCAPED}\[[^\]]*\]\(\s*([^)\s]+)(?:\s+(?:{TITLE}))?\s*\)")
# An HTML comment, over any number of lines; one that is never closed does not match.
COMMENT = re.compile(rf"{UNESCAPED}<!--.*?-->", re.DOTALL)


def find_links(text: str) -> list[str]:
    """The targets of the inline links (`[text](target "title")`, title optional), in order.

    Links in HTML comments are left out.
    """
    # A space, not nothing: the text on both sides of a comment must not join into a link.
    return INLINE_LINK.findall(COMMENT.sub(" ", text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkcheck", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('linkcheck')}")
    parser.add_argument("files", nargs="+", type=Path, help="markdown files to read")
    args = parser.parse_args(argv)
    for path in args.files:
        for link in find_links(path.read_text(encoding="utf-8")):
            print(f"{path}: {link}")
    return 0
