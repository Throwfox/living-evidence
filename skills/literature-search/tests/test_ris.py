from lit_search.sources.ris import first, parse_ris_text

RIS = (
    "﻿TY  - JOUR\n"
    "TI  - First title\n"
    "AB  - Line one of abstract\n"
    "  continues here.\n"
    "AU  - Doe J\n"
    "AU  - Roe K\n"
    "ER  -\n"
    "\n"
    "TY  - JOUR\n"
    "TI  - Second title\n"
    "ER  - "  # no trailing newline
)


def test_splits_records_on_er():
    blocks = parse_ris_text(RIS)
    assert [b["TI"] for b in blocks] == [["First title"], ["Second title"]]


def test_repeated_tags_accumulate():
    assert parse_ris_text(RIS)[0]["AU"] == ["Doe J", "Roe K"]


def test_continuation_lines_append_to_previous_tag():
    assert parse_ris_text(RIS)[0]["AB"] == ["Line one of abstract continues here."]


def test_bom_does_not_eat_first_tag():
    assert parse_ris_text(RIS)[0]["TY"] == ["JOUR"]


def test_first_helper():
    block = parse_ris_text(RIS)[0]
    assert first(block, "XX", "TI") == "First title"
    assert first(block, "XX") is None
