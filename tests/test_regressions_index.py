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

import pytest

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs" / "regressions.md"
ARCHIVE = ROOT / "docs" / "archive" / "regressions-narrative.md"
ENTRY = re.compile(r"^\*\*([A-Z]\d{2})\. (.+?)\*\*")
ENTRY_START = re.compile(r"^\*\*[A-Z]\d{2}\. ")
CODE = r"`[^`\s]+`"
# An index entry from the first character to the last: the bold id and title, the tests clause, the link, nothing else.
INDEX_ENTRY = re.compile(
    r"^\*\*(?P<id>[A-Z]\d{2})\. (?P<title>(?:(?!\*\*).)+)\*\* "
    rf"Tests(?: \((?P<total>\d+) in (?P<files>\d+) (?P<noun>files?)\))?: (?P<clause>none yet|{CODE}(?:, {CODE})*)\. "
    r"\[Narrative\]\(archive/regressions-narrative\.md#(?P<anchor>[a-z0-9-]+)\)$"
)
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
    groups = list(dict.fromkeys(group for group, _, _ in narrative))
    assert [line for line in INDEX.read_text(encoding="utf-8").split("\n") if line.startswith("## ")] == groups


def index_problems(text: str) -> list[str]:
    """What lets a narrative grow back into the index.

    After the opening (everything before the first group heading) a line is an index entry, from its bold id to its
    link and no further, a `## ` group heading or blank; an entry is followed by a blank line.
    """
    problems, lines, opening = [], text.split("\n"), True
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):
            opening = False
        elif opening or not line:
            continue
        elif not INDEX_ENTRY.match(line):
            problems.append(f"line {number} ({line[:60]!r}) is not an index entry, a group heading or blank")
        elif number < len(lines) and lines[number]:
            problems.append(f"line {number} ({line[:5]}) is followed by a line that is not blank")
    return problems


def test_every_line_after_the_opening_is_an_index_entry_a_group_heading_or_blank():
    """No narrative, on an entry's line or in paragraphs of its own, fits in the index."""
    assert index_problems(INDEX.read_text(encoding="utf-8")) == []


LINK = "[Narrative](archive/regressions-narrative.md#b-model-backends)"
REFS = "`tests/a.py::test_b01_x`, `tests/b.py::test_b01_y`"
GOOD = f"**B01. Retry transient errors.** Tests (4 in 2 files): {REFS}. {LINK}"
NARRATIVE = "*Learned:* a study met it, and the commit that fixed it made the loop wait."
OPENING = "# Regression list\n\nThe opening is prose, in as many paragraphs as it needs.\n\nGroups: [B](#b-models)."


def index_with(*body: str) -> str:
    return OPENING + "\n\n## B. Model backends\n\n" + "\n\n".join(body) + "\n"


def test_an_index_of_entries_under_group_headings_with_a_prose_opening_has_no_problem():
    assert index_problems(index_with(GOOD, GOOD.replace("B01", "B02").replace("Tests (4 in 2 files)", "Tests"))) == []
    assert index_problems(index_with("**B03. Nothing yet.** Tests: none yet. " + LINK)) == []


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(GOOD + " " + NARRATIVE, id="the narrative after the link"),
        pytest.param(GOOD.replace("** Tests", "** " + NARRATIVE + " Tests"), id="the narrative before the tests"),
        pytest.param(GOOD.replace("`tests/b.py::test_b01_y`", NARRATIVE), id="the narrative as the tests"),
        pytest.param(GOOD.replace("(4 in 2 files)", "(4 in 2 files, all fast)"), id="the count with a note"),
        pytest.param(GOOD.replace("[Narrative]", "[Narrative, in full]"), id="the link with a note"),
        pytest.param(GOOD + "  ", id="trailing spaces"),
        pytest.param(GOOD.replace("Tests (4 in 2 files): ", ""), id="no tests clause"),
        pytest.param(GOOD.replace(" " + LINK, ""), id="no link"),
        pytest.param(GOOD.replace(". [Narrative", ". See [Narrative"), id="a word before the link"),
    ],
)
def test_an_entry_line_with_anything_besides_its_parts_is_found_out(entry):
    assert index_problems(index_with(entry)) != []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param([GOOD, NARRATIVE], id="a narrative paragraph after an entry"),
        pytest.param([GOOD, NARRATIVE, NARRATIVE + " It was fixed."], id="several narrative paragraphs"),
        pytest.param([GOOD + "\n" + NARRATIVE], id="the narrative on the next line"),
        pytest.param([GOOD, "- " + NARRATIVE], id="a list item"),
        pytest.param([GOOD, "### Detail", NARRATIVE], id="a subheading"),
        pytest.param([GOOD + "\n" + GOOD.replace("B01", "B02")], id="two entries without a blank line"),
    ],
)
def test_text_after_the_opening_that_is_not_an_entry_or_a_group_heading_is_found_out(body):
    assert index_problems(index_with(*body)) != []


def slug(heading: str) -> str:
    """GitHub's anchor of a heading: lower case, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.removeprefix("## ").lower()).replace(" ", "-")


def test_every_narrative_link_reaches_the_group_of_the_archive_that_holds_its_id():
    """The link is to a group heading, so a new narrative entry does not move any other entry's link."""
    group_of = {ident: group for group, ident, _ in entries(ARCHIVE.read_text(encoding="utf-8"))}
    for line in INDEX.read_text(encoding="utf-8").split("\n"):
        match = INDEX_ENTRY.match(line)
        if not match:
            continue
        assert match["anchor"] == slug(group_of[match["id"]]), f"{match['id']}: the link is not to its group"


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
