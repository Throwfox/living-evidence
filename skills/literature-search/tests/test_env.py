from lit_search.env import SKILL_ENV_PATH, load_env_file


def test_loads_keys_skipping_comments_blanks_and_quotes(tmp_path):
    p = tmp_path / ".env"
    p.write_text(
        "# Elsevier\n"
        "\n"
        "ELSEVIER_API_KEY=abc123\n"
        'ELSEVIER_INSTTOKEN="tok en"\n'
        "export SCOPUS_API_KEY='s1'\n"
        "not a pair\n",
        encoding="utf-8",
    )
    env: dict = {}
    loaded = load_env_file(p, env)
    assert env == {"ELSEVIER_API_KEY": "abc123", "ELSEVIER_INSTTOKEN": "tok en", "SCOPUS_API_KEY": "s1"}
    assert loaded == ["ELSEVIER_API_KEY", "ELSEVIER_INSTTOKEN", "SCOPUS_API_KEY"]


def test_inline_comments_stripped_from_unquoted_values_only(tmp_path):
    p = tmp_path / ".env"
    p.write_text(
        "WOS_STARTER_API_KEY=abc123 # developer key\n"
        "ELSEVIER_API_KEY=k#notacomment\n"
        'SCOPUS_API_KEY="has # inside quotes"\n'
        "ELSEVIER_INSTTOKEN= # nothing but a comment\n",
        encoding="utf-8",
    )
    env: dict = {}
    load_env_file(p, env)
    assert env == {
        "WOS_STARTER_API_KEY": "abc123",
        "ELSEVIER_API_KEY": "k#notacomment",   # '#' only starts a comment after whitespace
        "SCOPUS_API_KEY": "has # inside quotes",
    }


def test_empty_placeholder_values_are_ignored(tmp_path):
    p = tmp_path / ".env"
    p.write_text("ELSEVIER_API_KEY=\nELSEVIER_INSTTOKEN=  \n", encoding="utf-8")
    env: dict = {}
    assert load_env_file(p, env) == []
    assert env == {}


def test_real_environment_wins_over_file(tmp_path):
    p = tmp_path / ".env"
    p.write_text("ELSEVIER_API_KEY=from_file\n", encoding="utf-8")
    env = {"ELSEVIER_API_KEY": "from_shell"}
    assert load_env_file(p, env) == []
    assert env["ELSEVIER_API_KEY"] == "from_shell"


def test_missing_file_is_a_noop(tmp_path):
    env: dict = {}
    assert load_env_file(tmp_path / "nope.env", env) == []
    assert env == {}


def test_default_path_is_skill_root():
    assert SKILL_ENV_PATH.name == ".env"
    assert (SKILL_ENV_PATH.parent / "SKILL.md").exists()
