"""Live checks against the real Embase API. Opt-in:
    python -m pytest -m smoke        (key from env or skills/literature-search/.env)
If the parse assertions fail, save the raw response (http.urllib_get_text output)
over tests/fixtures/embase_search_page.xml (scrubbed) and fix the parser against
it - the fixture was built from Elsevier's guide, not captured from a live call."""
import os

import pytest

from lit_search import http
from lit_search.env import SKILL_ENV_PATH, load_env_file
from lit_search.sources import embase

# Private copy: never mutate os.environ, or the key would leak into every other test.
_ENV = dict(os.environ)
load_env_file(SKILL_ENV_PATH, _ENV)

pytestmark = pytest.mark.smoke


@pytest.mark.skipif(not _ENV.get("ELSEVIER_API_KEY"), reason="ELSEVIER_API_KEY not set")
def test_embase_live():
    try:
        recs = embase.search("'semaglutide'/exp AND [2024-2024]/py", http.urllib_get_text,
                             api_key=_ENV["ELSEVIER_API_KEY"],
                             insttoken=_ENV.get("ELSEVIER_INSTTOKEN"), max_results=5)
    except http.AuthError as e:
        # pytrace=False: a full traceback would print the request headers, i.e. the key.
        pytest.fail(f"Embase rejected the key ({e}). Check ELSEVIER_API_KEY is the bare 32-hex key "
                    "(no 'API Key' label) and that it has Embase API entitlement.", pytrace=False)
    assert len(recs) == 5
    assert all(r["paper_id"].startswith("EMBASE:") and r["title"] for r in recs)
    assert any(r["abstract"] for r in recs)
    assert any(r["pmid"] for r in recs)
