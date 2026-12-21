"""The `linkcheck` command: list the inline links of markdown files."""

import argparse
import re
from pathlib import Path

INLINE_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def find_links(text: str) -> list[str]:
    """The targets of the inline links (`[text](target)`) in `text`, in order."""
    return INLINE_LINK.findall(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkcheck", description=__doc__)
    parser.add_argument("files", nargs="+", type=Path, help="markdown files to read")
    args = parser.parse_args(argv)
    for path in args.files:
        for link in find_links(path.read_text(encoding="utf-8")):
            print(f"{path}: {link}")
    return 0
