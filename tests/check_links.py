#!/usr/bin/env python3
"""Looks up every link in README.md, CONTRIBUTING.md and docs/ that stays inside the repo: is the file there, and does it have the
heading that the link names? A link to a heading that was renamed still opens the page, but at its top, and nobody notices.
tests/test-repo.sh runs it. It needs nothing else and changes nothing. Exit 1 names the broken links."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def anchors(page):
    """The names GitHub gives the headings of PAGE: small letters, no punctuation, hyphens for spaces."""
    text = re.sub(r"^```.*?^```", "", page.read_text(), flags=re.S | re.M)  # a comment in a shell example is no heading
    names = set()
    for title in re.findall(r"^#+ (.+)$", text, flags=re.M):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).lower()
        names.add(re.sub(r"[^\w\- ]", "", title).strip().replace(" ", "-"))
    return names


bad = []
for page in [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").glob("*.md"))]:
    for link in re.findall(r"\]\(([^)\s]+)\)", page.read_text()):
        if re.match(r"[a-z]+:", link):
            continue  # another web site
        name, _, heading = link.partition("#")
        target = (page.parent / name).resolve() if name else page
        if not target.exists():
            bad.append(f"{page.name}: {link}: no such file")
        elif heading and heading not in anchors(target):
            bad.append(f"{page.name}: {link}: no such heading")
print("\n".join(bad))
sys.exit(bool(bad))
