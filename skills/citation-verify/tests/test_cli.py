import json
import sys
from unittest.mock import AsyncMock, patch

import pytest
from datetime import datetime, UTC

from citation_verify.models import CanonicalRecord, VerificationRecord, CitationQuery
from citation_verify import cli


def _rec():
    return VerificationRecord(
        query=CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"}),
        status="verified",
        canonical=CanonicalRecord(
            pmid="38564681", doi="10.1200/JCO.23.01030", title="x",
            authors=["Unger JM"], journal="J Clin Oncol", year=2024,
            volume="42", issue="13", pages="1488-1500",
            publication_type=["Journal Article"],
        ),
        source_of_truth="pubmed", confidence="high",
        warnings=[], diff=None, cache_hit=False, fetched_at=datetime.now(UTC),
    )


def test_cli_single_outputs_json(capsys):
    with patch("citation_verify.cli.verify", new=AsyncMock(return_value=_rec())):
        rc = cli.main(["PMID:38564681"])
    assert rc == 0
    out = capsys.readouterr().out
    obj = json.loads(out)
    assert obj["status"] == "verified"
    assert obj["pmid"] == "38564681"
    assert "nlm" in obj["formatted"]


def test_cli_batch_from_stdin(capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("PMID:1\nPMID:2\n"))
    with patch("citation_verify.cli.verify_batch",
               new=AsyncMock(return_value=[_rec(), _rec()])):
        rc = cli.main(["--batch", "-"])
    assert rc == 0
    out = capsys.readouterr().out
    arr = json.loads(out)
    assert len(arr) == 2


def test_cli_unknown_style_errors(capsys):
    rc = cli.main(["PMID:1", "--style", "bogus"])
    assert rc == 2
