"""Find the anchors in a markdown text: what the part after `#` in a link to it can be."""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from html import unescape

# Stands for something that a reader does not see: a comment, an HTML tag, an image. No anchor
# keeps it, and it is not a space: a line that starts with a comment does not start with a `#`.
HIDDEN = "\0"
# Stands for a `_` that is text and no mark of emphasis, such as one in code.
UNDERSCORE = "\1"

# The start of a line in a block quote, and of a list item.
QUOTE = r"(?: {0,3}> ?)"
MARKER = r"(?:[-+*]|[0-9]{1,9}[.)])[ \t]"
LIST_ITEM = re.compile(rf" {{0,3}}{MARKER}")
# A line indented this much is code, unless it goes on with a paragraph or stands in a list.
INDENTED = re.compile(r" {0,3}\t| {4}")
# The first line of a fenced code block, which can stand in a block quote or a list item. After
# backticks there is no other backtick on the line: that would be code in a line of text.
FENCE = re.compile(
    rf"(?P<quote>{QUOTE}*+)[ \t]*(?:{MARKER}[ \t]*)*(?P<fence>`{{3,}}(?![^\n]*`)|~{{3,}})"
)
HEADING = re.compile(r" {0,3}#{1,6}[ \t](?P<text>.*)")
CLOSING_MARKS = re.compile(r"(?:^|[ \t])#+[ \t]*$")
UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*")
# A horizontal rule, such as `***`.
RULE = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
# The end of a line when the next one does not go on with the same paragraph.
END_OF_BLOCK = re.compile(
    rf"\n(?=[ \t]*(?:\n|\Z)|[ \t]*(?:>|{MARKER}|`{{3}}|~{{3}})"
    rf"| {{0,3}}#{{1,6}}[ \t]|{UNDERLINE.pattern}(?:\n|\Z))"
)
# `[label]: address`, which `[text][label]` refers to.
DEFINITION = re.compile(r"^ {0,3}\[((?:\\.|[^\[\]\\])+)\]:", re.MULTILINE)

ESCAPE = r"\\(?P<escaped>[!-/:-@\[-`{-~])"
# Code ends at as many backticks as it starts with. Without these the backticks are text, and they
# are taken all at once: the last of them do not start code either.
CODE = r"(?P<ticks>`++)(?P<code>[\s\S]+?)(?<!`)(?P=ticks)(?!`)|`++"
ATTRIBUTE = r"""\s+([A-Za-z_:][\w.:-]*+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>`]+))?"""
TAG = rf"(?P<tag></?[A-Za-z][A-Za-z0-9-]*+(?:{ATTRIBUTE})*+\s*/?>)"
TITLE = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)"""
# The address and title of a link, in their parentheses. The address can have pairs of them.
INNER_PAIR = r"\((?:\\.|[^()\\\s])*+\)"
PAIR = rf"\((?:\\.|[^()\\\s]|{INNER_PAIR})*+\)"
TARGET = rf"\(\s*(?:<[^<>\n]*>|(?:\\.|[^()\\\s]|{PAIR})*+)(?:\s+(?:{TITLE}))?\s*\)"
# A `<!--`, or what can have one in it that starts no comment.
COMMENT_OR_TEXT = re.compile(rf"{ESCAPE}|{CODE}|{TAG}|\]{TARGET}|(?P<comment><!--)")
TAG_OR_TEXT = re.compile(rf"{ESCAPE}|{CODE}|{TAG}")
AUTOLINK = r"<(?P<autolink>[A-Za-z][A-Za-z0-9+.-]+:[^\s<>]*)>"
REFERENCE = r"(?P<reference>&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]*);)"
NOT_PLAIN = re.compile(rf"{ESCAPE}|{CODE}|{TAG}|{AUTOLINK}|{REFERENCE}")
# The text of a link or an image; brackets in it come in pairs.
LABEL = r"\[((?:[^\[\]]|\[[^\[\]]*+\])*+)\]"
LINK = re.compile(rf"{LABEL}(?:{TARGET}|\[([^\[\]]*+)\])")
IMAGE = re.compile(rf"!(?:{LINK.pattern}|{LABEL})")


def find_anchors(text: str) -> set[str]:
    """The anchors of the headings in a markdown text, and the `id` and `name` of its tags."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = list(find_blocks(text))
    labels = {
        normalize(hide_marks(label)) for block in blocks for label in DEFINITION.findall(block)
    }
    anchors: set[str] = set()
    repeats: Counter[str] = Counter()
    for heading in find_headings(blocks):
        first = anchor = make_anchor(visible_text(heading, labels))
        while anchor in anchors:
            repeats[first] += 1
            anchor = f"{first}-{repeats[first]}"
        anchors.add(anchor)
    # Added last: on GitHub a name does not make the anchor of a heading taken.
    return anchors.union(*map(find_names, blocks))


def find_blocks(text: str) -> Iterator[str]:
    """The headings, the lines under headings, and the paragraphs of the text, in order.

    Comments are replaced by `HIDDEN`. A blank line or a block of code gives an empty string.
    """
    # A `<!--` after the last `-->` is never closed, so it starts no comment.
    last_close = text.rfind("-->")
    in_list = False
    start = 0
    while start < len(text):
        line = text[start : end_of_line(text, start)]
        if LIST_ITEM.match(line):
            in_list = True
        elif line and not line.startswith((" ", "\t")):
            in_list = False
        is_code = not in_list and INDENTED.match(line)
        if is_code or not line.strip():
            yield ""
            start += len(line) + 1
            continue
        fence = FENCE.match(line)
        if fence:
            yield ""
            start = end_of_fence(text, start + len(line) + 1, fence, in_list)
            continue
        one_line = HEADING.match(line) or UNDERLINE.fullmatch(line)
        find_end = end_of_line if one_line else end_of_block
        end = find_end(text, start)
        block = ""
        while comment := find_comment(text, start, end, last_close):
            block += text[start : comment[0]] + HIDDEN
            start = comment[1]
            if start > end:
                # The end was in the comment, so it did not count.
                end = find_end(text, start)
        yield block + text[start:end]
        start = end + 1


def end_of_line(text: str, start: int) -> int:
    end = text.find("\n", start)
    return len(text) if end == -1 else end


def end_of_block(text: str, start: int) -> int:
    end = END_OF_BLOCK.search(text, start)
    return end.start() if end else len(text)


def end_of_fence(text: str, start: int, opening: re.Match[str], in_list: bool) -> int:
    """Where the text goes on after a fenced code block whose first line ends before `start`."""
    fence = opening["fence"]
    # In a list the block is indented as far as the text of the list item.
    indent = "[ \t]*" if in_list else " {0,3}"
    closing = re.compile(rf"{indent}{fence[0]}{{{len(fence)},}}[ \t]*")
    quote = re.compile(rf"{QUOTE}+")
    while start < len(text):
        end = end_of_line(text, start)
        line = text[start:end]
        if opening["quote"]:
            prefix = quote.match(line)
            if not prefix:
                # The block quote ends here, and the code in it too.
                return start
            line = line[prefix.end() :]
        start = end + 1
        if closing.fullmatch(line):
            break
    return start


def find_comment(text: str, start: int, end: int, last_close: int) -> tuple[int, int] | None:
    """The start and the end of the first comment that starts between `start` and `end`."""
    for match in COMMENT_OR_TEXT.finditer(text, start, end):
        # From the `--` of the `<!--` on: `<!-->` and `<!--->` are whole comments.
        if match["comment"] and match.start() + 2 <= last_close:
            return match.start(), text.index("-->", match.start() + 2) + 3
    return None


def find_names(block: str) -> Iterator[str]:
    """The values of the `id` and `name` attributes of the HTML tags in a block."""
    for match in TAG_OR_TEXT.finditer(block):
        tag = match["tag"]
        if tag and not tag.startswith("</"):
            for attribute, value in re.findall(ATTRIBUTE, tag):
                if attribute.lower() in ("id", "name"):
                    yield value[1:-1] if value.startswith(('"', "'")) else value


def find_headings(blocks: list[str]) -> Iterator[str]:
    """The markdown of each heading, without the `#` marks or the line under it."""
    before = ""
    for block in blocks:
        heading = HEADING.fullmatch(block)
        if heading:
            yield CLOSING_MARKS.sub("", heading["text"]).strip(" \t")
            before = ""
        elif UNDERLINE.fullmatch(block):
            line = before.rpartition("\n")[2].strip(" \t")
            if can_be_heading(before, line):
                yield line
            before = ""
        else:
            before = block


def can_be_heading(block: str, line: str) -> bool:
    """Whether a line of `=` or `-` under a block makes a heading of its last line."""
    if LIST_ITEM.match(block) or re.match(QUOTE, block):
        return False
    if line.startswith(HIDDEN) or RULE.fullmatch(line) or DEFINITION.match(line):
        return False
    # Not a line of only HTML tags.
    return bool(hide_marks(line).replace(HIDDEN, "").strip())


def visible_text(heading: str, labels: set[str]) -> str:
    """The text that a reader sees; marks that no anchor keeps, such as `*`, can still be in it.

    `labels` are those of the link definitions: `[text][label]` is a link when there is one.
    """

    def is_link(text: str, label: str | None) -> bool:
        return label is None or normalize(label or text) in labels

    def replace_image(match: re.Match[str]) -> str:
        text, label, only_label = match.groups()
        if only_label is None:
            return HIDDEN if is_link(text, label) else match[0]
        return HIDDEN if normalize(only_label) in labels else match[0]

    def replace_link(match: re.Match[str]) -> str:
        return HIDDEN + match[1] + HIDDEN if is_link(match[1], match[2]) else match[0]

    text = IMAGE.sub(replace_image, hide_marks(heading))
    return drop_emphasis(LINK.sub(replace_link, text)).replace(UNDERSCORE, "_")


def normalize(label: str) -> str:
    """The label of a link definition as it is compared."""
    return " ".join(label.split()).casefold()


def hide_marks(text: str) -> str:
    """The text without HTML tags, and with no marks in its code, escapes and references."""

    def replace(match: re.Match[str]) -> str:
        if match["tag"]:
            return HIDDEN
        if match["reference"]:
            plain = unescape(match["reference"])
        else:
            plain = match["escaped"] or match["code"] or match["autolink"]
        if plain is None:
            return match[0]
        # One space on both sides of code is not part of it: it keeps a backtick in the code apart.
        if match["code"] and plain.strip(" ") and plain[0] == plain[-1] == " ":
            plain = plain[1:-1]
        plain = plain.replace("_", UNDERSCORE)
        return HIDDEN + re.sub(r"[!-,./:-@\[-`{-~]", HIDDEN, plain) + HIDDEN

    return NOT_PLAIN.sub(replace, text)


def drop_emphasis(text: str) -> str:
    """The text without the `_` that mark emphasis; a `_` in a word, as in `a_b`, is no mark.

    The other marks of emphasis need no care: an anchor never has a `*` or `~`.
    """
    # The runs of `_` are at the odd places.
    parts = re.split(r"(_+)", text)
    # The places of the runs that are not closed yet.
    opened: list[int] = []
    for place in range(1, len(parts), 2):
        # Only the first and the last part can be empty; the ends of the text count as a space.
        before, after = parts[place - 1][-1:] or " ", parts[place + 1][:1] or " "
        if not before.isspace() and not is_word(after):
            while opened and parts[place]:
                opening = opened[-1]
                count = min(len(parts[opening]), len(parts[place]))
                parts[opening] = parts[opening][count:]
                parts[place] = parts[place][count:]
                if not parts[opening]:
                    opened.pop()
        if parts[place] and not after.isspace() and not is_word(before):
            opened.append(place)
    return "".join(parts)


def is_word(char: str) -> bool:
    """Whether a character is a letter, a mark that belongs to letters (as in Hindi) or a digit."""
    category = unicodedata.category(char)
    return category[0] in "LM" or category == "Nd"


def make_anchor(text: str) -> str:
    """The anchor that GitHub makes from the text of a heading, before it adds a number."""
    kept = (char for char in text.lower() if char in " -_" or is_word(char))
    return "".join(kept).replace(" ", "-")
