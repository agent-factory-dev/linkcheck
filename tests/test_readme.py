import re
from pathlib import Path

README = Path(__file__).parent.parent / "README.md"


def test_github_links_use_the_current_name_of_the_organisation():
    owners = re.findall(r"https://github\.com/([^/\s)]+)", README.read_text(encoding="utf-8"))

    assert set(owners) == {"agent-factory-dev"}
