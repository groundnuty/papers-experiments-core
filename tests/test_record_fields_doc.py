"""docs/records.md, the reference of the run record's fields, holds every field of the latest schema (#571).

Its sections, their fields in order, each field's types and whether it is optional are read from the schema itself
(`expcore.records.schema`), so a field added, removed, retyped or made optional without the page fails here. The closed
vocabularies it lists are compared with the constants it names. The infrastructure kinds are compared with the core's
own constant, never with the live registry: what a platform registered depends on what an earlier test imported (#573).
"""

import re
from pathlib import Path

import pytest

from expcore.errors import CORE_KINDS
from expcore.loop.config import MALFORMED_POLICIES
from expcore.loop.outcomes import OUTCOMES
from expcore.loop.records import TOOL_STATUSES
from expcore.plugin import WAIT_KINDS
from expcore.records import schema
from expcore.records.schema import FAILURE_KINDS

PAGE = Path(__file__).resolve().parents[1] / "docs" / "records.md"
SECTION = re.compile(r"^### `([a-z_]+)`$", re.M)
ROW = re.compile(r"^\| `([a-z_0-9]+)` \| ([^|]+) \| ([^|]+) \| (.+) \|$", re.M)
CODE = re.compile(r"`([^`]+)`")


def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def fields_part(text: str) -> str:
    _head, sep, rest = text.partition("\n## Sections and fields\n")
    assert sep, "the page has no 'Sections and fields' part"
    return rest.split("\n## ", 1)[0]


def tables(text: str) -> dict[str, list[tuple[str, str, str, str]]]:
    """Each section's rows, (field, type, present, meaning), in the page's order."""
    part = fields_part(text)
    found: dict[str, list[tuple[str, str, str, str]]] = {}
    marks = list(SECTION.finditer(part))
    for i, mark in enumerate(marks):
        body = part[mark.end() : marks[i + 1].start() if i + 1 < len(marks) else len(part)]
        found[mark.group(1)] = [tuple(cell.strip() for cell in row.groups()) for row in ROW.finditer(body)]
    return found


def type_cell(types: tuple[type, ...]) -> str:
    return " or ".join("None" if t is type(None) else t.__name__ for t in types)


def vocabulary_row(text: str, name: str) -> str:
    for line in text.splitlines():
        if line.startswith(f"| {name} |"):
            return line.split("|")[2]
    raise AssertionError(f"the page lists no vocabulary {name!r}")


LATEST = schema.SCHEMAS[-1].name


def test_the_page_names_the_latest_schema():
    assert f"`{LATEST}`" in page()


def test_the_page_has_every_section_of_the_schema_in_its_order():
    assert list(tables(page())) == list(schema.SECTIONS)


@pytest.mark.parametrize("section", list(schema.SECTIONS))
def test_each_section_lists_its_fields_in_order_with_their_types_and_presence(section):
    rows = tables(page())[section]
    fields = schema.fields_of(section, LATEST)
    optional = schema.optional_in(section, LATEST)
    assert [row[0] for row in rows] == list(fields)
    for field, type_text, present, meaning in rows:
        assert type_text == type_cell(fields[field]), f"{section}.{field}: type"
        expected = "optional" if field in optional else "always"
        assert present.split(":")[0] == expected, f"{section}.{field}: presence"
        assert meaning, f"{section}.{field}: no meaning"


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("Tool-call statuses", TOOL_STATUSES),
        ("Outcome names", OUTCOMES),
        ("Wait kinds", WAIT_KINDS),
        ("Failed-request kinds", FAILURE_KINDS),
        ("Malformed-call policy", MALFORMED_POLICIES),
    ],
)
def test_each_closed_vocabulary_lists_exactly_the_values_of_its_constant(name, values):
    assert CODE.findall(vocabulary_row(page(), name)) == list(values)


@pytest.mark.parametrize(("heading", "values"), [("Outcome names", OUTCOMES), ("Tool-call statuses", TOOL_STATUSES)])
def test_each_detail_table_has_one_row_per_value_of_its_constant(heading, values):
    """The outcome names and the tool-call statuses also have a table of their own, one row per value, in order."""
    text = page()
    start = text.index(f"\n### {heading}\n")
    body = text[start + 1 :].split("\n#", 1)[0]  # from the heading to the next heading
    firsts = re.findall(r"^\| `([a-z_]+)` \|", body, re.M)
    assert firsts == list(values)


def test_the_core_s_infrastructure_kinds_are_listed_from_its_own_constant():
    listed = vocabulary_row(page(), "Infrastructure kinds").partition(";")[0]
    assert CODE.findall(listed) == list(CORE_KINDS)


def test_the_checks_fail_on_a_dropped_row_and_a_changed_type():
    """The parser finds what it compares: a page with one row dropped, or one type changed, would not pass."""
    text = page()
    first = next(ROW.finditer(fields_part(text)))
    dropped = tables(text.replace(first.group(0) + "\n", "", 1))
    assert len(dropped["record"]) == len(tables(text)["record"]) - 1
    retyped = tables(text.replace(first.group(0), first.group(0).replace(f"| {first.group(2)} |", "| float |", 1), 1))
    assert retyped["record"][0][1] == "float" != type_cell(schema.fields_of("record", LATEST)[first.group(1)])
