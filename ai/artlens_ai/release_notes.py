"""The latest app releases from CHANGELOG.md, as the website's saved list (website/data/updates.json).

Standard library only: the KPI workflow (.github/scripts/kpi_report.py) runs this without the project's
dependencies, so the saved list is rebuilt with every KPI report.
"""

import json
import re

MAX_TEXT = 300
MAX_UPDATES = 10


def clean(text: str | None) -> str | None:
    """Plain, single-line text, cut to MAX_TEXT characters. Never HTML: the site inserts it as text."""
    if text is None:
        return None
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return flat[:MAX_TEXT] or None


RELEASE = re.compile(r"^## \[(?P<version>[0-9]+\.[0-9]+\.[0-9]+)\]\([^)]*\) \((?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})\)$")
SECTION = re.compile(r"^### (?P<name>.+)$")
ITEM = re.compile(r"^\* (?P<text>.+)$")
# Links, commit hashes and issue references are left out: the page shows the change itself.
LINK = re.compile(r"\s*\(\[[0-9a-f]{7}\]\([^)]*\)\)|,?\s*closes \[#[0-9]+\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)")
SHOWN_SECTIONS = {
    "Features": "new",
    "Bug Fixes": "fix",
    "Performance": "improvement",
    "Performance Improvements": "improvement",
}


def updates(changelog: str, limit: int = MAX_UPDATES) -> list[dict]:
    """The latest releases from a release-please CHANGELOG.md: version, date and what changed."""
    releases: list[dict] = []
    section = None
    for line in changelog.splitlines():
        if match := RELEASE.match(line):
            if len(releases) == limit:
                break
            releases.append({"version": match["version"], "date": match["date"], "changes": []})
            section = None
        elif match := SECTION.match(line):
            section = match["name"].strip()
        elif (match := ITEM.match(line)) and releases and section in SHOWN_SECTIONS:
            text = clean(LINK.sub(lambda m: m.group(1) or "", match["text"]).replace("**", ""))
            if text and text not in {c["text"] for c in releases[-1]["changes"]}:
                releases[-1]["changes"].append({"kind": SHOWN_SECTIONS[section], "text": text})
    return releases


def as_json(data: list[dict]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
