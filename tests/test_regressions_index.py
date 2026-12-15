"""The regression index and the narrative it points to stay in step (#566).

`docs/regressions.md` holds one line per regression id: the failure, the tests that hold it, a link to the id's group in
`docs/archive/regressions-narrative.md`. The index is not asked to be complete: it names up to a few tests per id, and
a test that is added later need not appear in it. It is asked not to be wrong: its ids, titles and order are the
narrative's, its links reach the group that holds the id, and every test it names exists and starts its docstring
with the id.
"""

import ast
import functools
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs" / "regressions.md"
ARCHIVE = ROOT / "docs" / "archive" / "regressions-narrative.md"
ENTRY = re.compile(r"^\*\*([A-Z]\d{2})\. (.+?)\*\*")
ENTRY_START = re.compile(r"^\*\*[A-Z]\d{2}\. ")
LINK = re.compile(r"\[Narrative\]\(archive/regressions-narrative\.md#([^)]+)\)")
TEST_REF = re.compile(r"`(tests/[^`:]+\.py)::([^`]+)`")
ID = re.compile(r"([A-Z]\d{2})\b")


def entries(text: str) -> list[tuple[str, str, str]]:
    """(group heading, id, title) of every entry, in file order."""
    group, found = "", []
    for line in text.split("\n"):
        if line.startswith("## "):
            group = line
        match = ENTRY.match(line)
        if match:
            found.append((group, match.group(1), match.group(2)))
    return found


@functools.cache
def docstrings(path: str) -> dict[str, str]:
    """Function name to docstring of every function of a test file."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    return {
        node.name: ast.get_docstring(node) or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def test_the_index_holds_the_narratives_ids_titles_and_groups_in_its_order():
    """Nothing is dropped, added or reordered when the narrative moved out of the index."""
    index, narrative = entries(INDEX.read_text(encoding="utf-8")), entries(ARCHIVE.read_text(encoding="utf-8"))
    assert narrative, "the narrative has no entry"
    assert [i for _, i, _ in index] == [i for _, i, _ in narrative]
    assert index == narrative


def test_an_index_entry_is_one_line_so_that_no_narrative_grows_back_into_it():
    lines = INDEX.read_text(encoding="utf-8").split("\n")
    for number, line in enumerate(lines):
        if ENTRY.match(line):
            following = lines[number + 1] if number + 1 < len(lines) else ""
            assert following == "", f"{line[:5]} continues on the next line: the narrative belongs in the archive"


def slug(heading: str) -> str:
    """GitHub's anchor of a heading: lower case, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.removeprefix("## ").lower()).replace(" ", "-")


def test_every_narrative_link_reaches_the_group_of_the_archive_that_holds_its_id():
    """The link is to a group heading, so a new narrative entry does not move any other entry's link."""
    group_of = {ident: group for group, ident, _ in entries(ARCHIVE.read_text(encoding="utf-8"))}
    for line in INDEX.read_text(encoding="utf-8").split("\n"):
        match = ENTRY.match(line)
        if not match:
            continue
        link = LINK.search(line)
        assert link, f"{match.group(1)} has no narrative link"
        assert link.group(1) == slug(group_of[match.group(1)]), f"{match.group(1)}: the link is not to its group"


def test_every_test_an_entry_names_exists_and_starts_its_docstring_with_the_id():
    named = 0
    for line in INDEX.read_text(encoding="utf-8").split("\n"):
        match = ENTRY.match(line)
        if not match:
            continue
        for path, function in TEST_REF.findall(line):
            named += 1
            assert (ROOT / path).is_file(), f"{match.group(1)}: {path} does not exist"
            doc = ID.match(docstrings(path).get(function, ""))
            assert doc, f"{match.group(1)}: {path} has no function {function} whose docstring starts with an id"
            assert doc.group(1) == match.group(1), f"{match.group(1)}: {function} is a test of {doc.group(1)}"
    assert named, "the index names no test"


def archive_problems(text: str) -> list[str]:
    """What keeps `grep -n '^\\*\\*C19\\.'` from finding a whole entry: a wrapped entry, a repeated id.

    The opening of the archive (its table of sources) comes before the first entry and is not looked at.
    """
    lines = text.split("\n")
    first = next((n for n, line in enumerate(lines) if ENTRY_START.match(line)), len(lines))
    problems, seen = [], set()
    for number, line in enumerate(lines[first:], first + 1):
        if not line or line.startswith("## "):
            continue
        if not ENTRY_START.match(line):
            problems.append(f"line {number} ({line[:40]!r}) is not an entry, a group heading or blank: an entry wraps")
            continue
        ident = line[2:5]
        if ident in seen:
            problems.append(f"line {number}: {ident} is an entry of the archive twice")
        seen.add(ident)
        following = lines[number] if number < len(lines) else ""
        if following:
            problems.append(f"line {number}: {ident} is followed by a line that is not blank")
    return problems


def test_every_archive_entry_is_one_line_so_that_grepping_its_id_finds_it_whole():
    assert archive_problems(ARCHIVE.read_text(encoding="utf-8")) == []


def test_an_archive_entry_that_wraps_or_repeats_an_id_is_found_out():
    entry = "**C19. A slot is held.** *Learned:* where. *Test:* what."
    body = "# Regression list\n\n## How to read an entry\n\n**ID. Title.** text\n\n## C. Campaign\n\n"
    assert archive_problems(body + entry + "\n\n**C20. Another.** text\n") == []
    assert archive_problems(body + entry.replace(" *Test:*", "\n*Test:*") + "\n") != []
    assert archive_problems(body + entry + "\n**C20. Another.** text\n") != []
    assert archive_problems(body + entry + "\n\n" + entry + "\n") != []
