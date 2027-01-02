"""What a README tells people to type, taken out of the README itself. Standard library only, and nothing about one project."""
import re


def section(text, heading):
    """The part of a Markdown file below this heading, up to the next one of the same size or larger."""
    found = re.search(rf"(?m)^(#+) {re.escape(heading)}\n", text)
    if not found:
        raise LookupError(f"there is no heading {heading!r}")
    rest = text[found.end():]
    end = re.search(rf"(?m)^#{{1,{len(found[1])}}} ", rest)
    return rest[:end.start()] if end else rest


def commands(part):
    """Every command in the blocks without a language, with sh or with powershell. One that goes on after a backslash stays in one piece."""
    blocks = re.findall(r"(?ms)^```(\w*)\n(.*?)^```", part)
    joined = "\n".join(block for language, block in blocks if language in ("", "sh", "powershell")).replace("\\\n", "\\\0")
    return [line.replace("\0", "\n") for line in joined.splitlines() if line.strip()]


def in_line(part, words):
    """The command that stands in the text right after these words."""
    found = re.search(rf"{re.escape(words)}\s*`([^`]+)`", part)
    if not found:
        raise LookupError(f"there is no command after {words!r}")
    return found[1]


# Stands in for curl in a box without internet: files of the project come from the folder /repo, as GitHub would serve them.
CURL = """#!/bin/sh
for word in "$@"; do address=$word; done
case "$1 $address" in
  "-O https://raw.githubusercontent.com/@PROJECT@/main/"*) file=${address#https://raw.githubusercontent.com/@PROJECT@/main/}; cp "/repo/$file" "$(basename "$file")" ;;
  *) echo "curl: this test does not know $*" >&2; exit 6 ;;
esac
"""
