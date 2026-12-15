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
TEST_REF = re.compile(r"`(tests/[\w/]+\.py)::((?:Test\w*::)?test\w*)`")
MAX_TESTS = 2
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


def collected_docstrings(tree: ast.Module) -> dict[str, str]:
    """The docstring of every test pytest collects from a module, by its node id within the file.

    That is a module-level function named `test*` (key `test_x`) and a method named `test*` of a module-level class
    named `Test*` (key `TestC::test_x`). A function nested in another, a nested class, and a method of any other class
    are no test of the file, so they are not indexed and no name used twice can hide another.
    """
    functions = ast.FunctionDef | ast.AsyncFunctionDef
    found = {}
    for node in tree.body:
        if isinstance(node, functions) and node.name.startswith("test"):
            found[node.name] = ast.get_docstring(node) or ""
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for member in node.body:
                if isinstance(member, functions) and member.name.startswith("test"):
                    found[f"{node.name}::{member.name}"] = ast.get_docstring(member) or ""
    return found


@functools.cache
def docstrings(path: str) -> dict[str, str]:
    return collected_docstrings(ast.parse((ROOT / path).read_text(encoding="utf-8")))


NESTED_SCOPES = '''
def helper():
    def test_inner():
        """C01: a function nested in a helper."""

class TestThing:
    def test_a(self):
        """C02: a method of a Test class."""

    def helper(self):
        """C07: not a test."""

    class TestNested:
        def test_deep(self):
            """C03: a method of a nested class."""

class Plain:
    def test_a(self):
        """C04: a method of a class pytest does not collect."""

async def test_top():
    """C05: a top-level coroutine."""

    def test_top():
        """C06: nested, under the same name."""

def test_without_a_docstring():
    pass
'''


def test_only_top_level_tests_and_the_methods_of_test_classes_are_indexed_by_their_node_id():
    assert collected_docstrings(ast.parse(NESTED_SCOPES)) == {
        "TestThing::test_a": "C02: a method of a Test class.",
        "test_top": "C05: a top-level coroutine.",
        "test_without_a_docstring": "",
    }


def test_the_index_holds_the_narratives_ids_titles_and_groups_in_its_order():
    """Nothing is dropped, added or reordered when the narrative moved out of the index."""
    index, narrative = entries(INDEX.read_text(encoding="utf-8")), entries(ARCHIVE.read_text(encoding="utf-8"))
    assert narrative, "the narrative has no entry"
    assert [i for _, i, _ in index] == [i for _, i, _ in narrative]
    assert index == narrative
    groups = list(dict.fromkeys(group for group, _, _ in narrative))
    assert [line for line in INDEX.read_text(encoding="utf-8").split("\n") if line.startswith("## ")] == groups


def parse_tests_clause(entry: re.Match[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """The (file, test) references of an entry's tests clause, and what is wrong with the clause.

    The clause is "none yet" (with no count), or one to MAX_TESTS references `tests/<file>.py::<test>` from distinct
    files, none under a `support` directory, each parsed whole, and, when there is a count, "N in M files" with
    N >= M >= the number of references and the noun in agreement with M.
    """
    ident, clause, total = entry["id"], entry["clause"], entry["total"]
    if clause == "none yet":
        return [], ([f"{ident}: 'none yet' has a count of tests"] if total else [])
    refs, problems = [], []
    for part in clause.split(", "):
        ref = TEST_REF.fullmatch(part)
        if ref:
            refs.append((ref[1], ref[2]))
        else:
            problems.append(f"{ident}: {part} is not a reference `tests/<file>.py::<test>` (or `::Class::<test>`)")
    paths = [path for path, _ in refs]
    if problems:
        return refs, problems
    if len(paths) > MAX_TESTS:
        problems.append(f"{ident}: {len(paths)} tests named, at most {MAX_TESTS}")
    if len(set(paths)) != len(paths):
        problems.append(f"{ident}: two tests of one file named, each must be from a different file")
    problems += [f"{ident}: {path} is a test helper, not a test file" for path in paths if "support" in path.split("/")]
    if total:
        count, files = int(total), int(entry["files"])
        if not count >= files >= len(paths):
            problems.append(f"{ident}: '{total} in {files}' cannot hold the {len(paths)} files named")
        if (entry["noun"] == "file") != (files == 1):
            problems.append(f"{ident}: '{files} {entry['noun']}' has the wrong noun")
    return refs, problems


def index_problems(text: str) -> list[str]:
    """What lets a narrative grow back into the index, or an entry's tests clause say something false of itself.

    After the opening (everything before the first group heading) a line is an index entry, from its bold id to its
    link and no further, a `## ` group heading or blank; an entry is followed by a blank line, and its tests clause
    passes `parse_tests_clause`.
    """
    problems, lines, opening = [], text.split("\n"), True
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):
            opening = False
        elif opening or not line:
            continue
        elif not INDEX_ENTRY.match(line):
            problems.append(f"line {number} ({line[:60]!r}) is not an index entry, a group heading or blank")
        else:
            problems += parse_tests_clause(INDEX_ENTRY.match(line))[1]
            if number < len(lines) and lines[number]:
                problems.append(f"line {number} ({line[:5]}) is followed by a line that is not blank")
    return problems


def index_entries(text: str) -> list[re.Match[str]]:
    """The parsed entry lines of the index. A line that starts like an entry and does not parse is a failure."""
    found = []
    for line in text.split("\n"):
        if ENTRY_START.match(line):
            match = INDEX_ENTRY.match(line)
            assert match, f"{line[:60]!r} starts like an index entry and is not one"
            found.append(match)
    return found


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
    for match in index_entries(INDEX.read_text(encoding="utf-8")):
        assert match["anchor"] == slug(group_of[match["id"]]), f"{match['id']}: the link is not to its group"


def test_every_test_an_entry_names_exists_and_starts_its_docstring_with_the_id():
    """Every entry's tests clause is parsed, so a reference that does not parse is a failure, not a skipped one."""
    named = 0
    for entry in index_entries(INDEX.read_text(encoding="utf-8")):
        refs, problems = parse_tests_clause(entry)
        assert not problems, problems
        for path, function in refs:
            named += 1
            assert (ROOT / path).is_file(), f"{entry['id']}: {path} does not exist"
            doc = ID.match(docstrings(path).get(function, ""))
            assert doc, f"{entry['id']}: {path} has no test {function} whose docstring starts with an id"
            assert doc[1] == entry["id"], f"{entry['id']}: {function} is a test of {doc[1]}"
    assert named, "the index names no test"


TEST_CLAUSES = [
    pytest.param("Tests: `tests/a.py::test_b01_x`.", id="one test, all of the id's"),
    pytest.param("Tests (3 in 1 file): `tests/a.py::test_b01_x`.", id="one test of three in one file"),
    pytest.param("Tests (2 in 2 files): `tests/a.py::test_b01_x`, `tests/b.py::test_b01_y`.", id="two of two"),
    pytest.param(
        "Tests (9 in 4 files): `tests/a.py::test_b01_x`, `tests/b.py::TestY::test_b01_y`.", id="a class method"
    ),
    pytest.param("Tests: none yet.", id="none yet"),
]
BAD_TEST_CLAUSES = [
    pytest.param("Tests: `tests/a.py:test_b01_x`.", id="one colon"),
    pytest.param("Tests: `tests/a.py`.", id="no test"),
    pytest.param("Tests: `tests/a.py::`.", id="empty test name"),
    pytest.param("Tests: `test_b01_x`.", id="no file"),
    pytest.param("Tests: `src/a.py::test_b01_x`.", id="not a test file"),
    pytest.param("Tests: `tests/a.txt::test_b01_x`.", id="not a python file"),
    pytest.param("Tests: `tests/a.py::helper`.", id="not a test function"),
    pytest.param("Tests: `tests/a.py::test_b01_x[1]`.", id="a parametrized id"),
    pytest.param("Tests: `tests/a.py::test_b01_x`, `tests/b.py:test_b01_y`.", id="the second one malformed"),
    pytest.param("Tests: `tests/a.py::test_b01_x`, `tests/b.py::test_b01_y`, `tests/c.py::test_b01_z`.", id="three"),
    pytest.param("Tests (3 in 1 file): `tests/a.py::test_b01_x`, `tests/a.py::test_b01_y`.", id="one file twice"),
    pytest.param("Tests: `tests/support/helper.py::test_b01_x`.", id="under tests/support"),
    pytest.param("Tests: `tests/e2e/support/helper.py::test_b01_x`.", id="under a nested support directory"),
    pytest.param("Tests (4 in 2 files): none yet.", id="none yet with a count"),
    pytest.param(
        "Tests (1 in 2 files): `tests/a.py::test_b01_x`, `tests/b.py::test_b01_y`.", id="fewer tests than files"
    ),
    pytest.param(
        "Tests (5 in 1 file): `tests/a.py::test_b01_x`, `tests/b.py::test_b01_y`.", id="two files named, one counted"
    ),
    pytest.param("Tests (2 in 3 files): `tests/a.py::test_b01_x`.", id="more files than tests"),
    pytest.param("Tests (3 in 2 file): `tests/a.py::test_b01_x`.", id="singular noun for two"),
    pytest.param("Tests (3 in 1 files): `tests/a.py::test_b01_x`.", id="plural noun for one"),
]


def entry_with_clause(clause: str) -> str:
    return f"**B01. Retry transient errors.** {clause} {LINK}"


@pytest.mark.parametrize("clause", TEST_CLAUSES)
def test_a_well_formed_tests_clause_has_no_problem(clause):
    assert index_problems(index_with(entry_with_clause(clause))) == []


@pytest.mark.parametrize("clause", BAD_TEST_CLAUSES)
def test_a_tests_clause_that_is_malformed_or_says_what_is_not_so_of_itself_is_found_out(clause):
    assert index_problems(index_with(entry_with_clause(clause))) != []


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
