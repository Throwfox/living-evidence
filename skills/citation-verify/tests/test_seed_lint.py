"""Verify the FDA RFI paragraph from the brainstorm prompt lints clean
once citations are enriched."""
from pathlib import Path
import pytest
from citation_verify import lint_file

pytestmark = pytest.mark.live

PARAGRAPH = """\
Clinical trials are the foundational mechanism translating biomedical discovery into approved therapeutics [IOM 2010 (DOI:10.17226/12900); NASEM 2022 (DOI:10.17226/26349)]. In oncology, trial participation is treated as part of standard of care for many patients [ASCO 2025 Special Report (DOI:10.1200/op-25-00233); IOM 2013 (NBK:NBK202108)]. Despite this, only ~7.1% of US adult cancer patients enroll in treatment trials [Unger 2024 JCO (PMID:38564681)]; when offered, 55% accept across all racial and ethnic groups [Unger 2021 JNCI (PMID:33022716)]. Early-phase trials are the rate-limiting step: cumulative probability of Phase 1 candidate reaching approval is ~13.8% [Wong 2019 Biostatistics (PMID:29394327)]; in oncology, ~70% of compounds fail between Phase 2 and Phase 3 [Hay 2014 Nat Biotechnol (PMID:24406927)]; restrictive eligibility criteria narrow already-small patient pools [Kim 2021 CCR (PMID:33563632)]. The economic and human cost is well-documented [DiMasi 2016 (PMID:26928437)].
"""


async def test_seed_paragraph_lints_clean(tmp_path):
    p = tmp_path / "rfi.md"
    p.write_text(PARAGRAPH)
    violations = await lint_file(p)
    fails = [v for v in violations if v.severity == "FAIL"]
    assert fails == [], f"unexpected FAIL violations: {fails}"
