from lit_search.availability import apply_to_state, check_sources
from lit_search.state import SearchState


def test_no_keys_marks_embase_wos_export_only():
    s = check_sources({}, paperclip_authenticated=False)
    assert s["pubmed"]["api"] is True
    assert s["embase"] == {"api": False, "manual_export": True, "insttoken": False,
                           "note": "Set ELSEVIER_API_KEY, or export RIS from embase.com -> cli.py embase-parse"}
    assert s["wos"] == {"api": False, "manual_export": True,
                        "note": "Set WOS_STARTER_API_KEY, or export RIS from webofscience.com -> cli.py wos-parse"}
    assert s["scopus"]["api"] is False
    assert s["paperclip"]["api"] is False


def test_keys_present():
    env = {"ELSEVIER_API_KEY": "k", "ELSEVIER_INSTTOKEN": "t", "WOS_STARTER_API_KEY": "w", "SCOPUS_API_KEY": "s"}
    s = check_sources(env, paperclip_authenticated=True)
    assert s["embase"]["api"] and s["embase"]["insttoken"]
    assert s["wos"]["api"] and s["scopus"]["api"] and s["paperclip"]["api"]


def test_apply_to_state():
    st = SearchState(slug="x", base_folder="/b")
    apply_to_state(st, check_sources({"ELSEVIER_API_KEY": "k", "WOS_STARTER_API_KEY": "w"}, paperclip_authenticated=False))
    assert st.embase_config == {"api_key_present": True, "insttoken_present": False}
    assert st.wos_config == {"api_key_present": True}
