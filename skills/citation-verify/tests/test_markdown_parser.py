from pathlib import Path
from citation_verify.parsers.markdown_parser import (
    parse_markdown_inline_cites, parse_references_section, parse_markdown_file,
)


def test_inline_with_pmid_identifier(tmp_path):
    md = "Some claim [Unger 2024 JCO (PMID:38564681)] then more text."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 1
    assert cites[0].hints["pmid"] == "38564681"
    assert cites[0].hints["author"] == "Unger"
    assert cites[0].hints["year"] == 2024


def test_inline_multi_cite_semicolon(tmp_path):
    md = "Trials are foundational [IOM 2010; NASEM 2021]."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 2
    assert cites[0].hints["author"] == "IOM"
    assert cites[1].hints["author"] == "NASEM"


def test_inline_bare_label_no_identifier(tmp_path):
    md = "First mention [Unger 2024 JCO]."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 1
    assert "pmid" not in cites[0].hints


def test_numeric_inline_with_pmid(tmp_path):
    md = "Cited [1] (PMID:38564681) and again [2] (DOI:10.1038/nbt.2786)."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 2
    assert cites[0].hints["pmid"] == "38564681"
    assert cites[1].hints["doi"] == "10.1038/nbt.2786"


def test_references_section_parsing(tmp_path):
    md = """
Some prose.

## References

1. Unger JM. Patterns of Trial Enrollment. J Clin Oncol. 2024;42(13):1488-1500. PMID: 38564681
2. Hay M. Clinical development success rates. Nat Biotechnol. 2014;32:40-51. PMID: 24406927
"""
    refs = parse_references_section(md)
    assert len(refs) == 2
    assert refs[0].hints["pmid"] == "38564681"
    assert refs[1].hints["pmid"] == "24406927"


def test_parse_markdown_file_combines(tmp_path):
    md_path = tmp_path / "doc.md"
    md_path.write_text(
        "Foundational [Unger 2024 JCO (PMID:38564681)] and bare [Unger 2024 JCO].\n\n"
        "## References\n\n"
        "1. Unger JM. J Clin Oncol. 2024. PMID: 38564681\n"
    )
    inline, references = parse_markdown_file(md_path)
    assert len(inline) == 2
    assert len(references) == 1
    assert all(c.source_path == md_path for c in inline)
