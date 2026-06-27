from living_evidence.tools.find.relevance import RelevanceJudge, FakeJudge, JudgeUnreachable
from living_evidence.tools.schema.models import Relevance


def test_fakejudge_returns_mapped_verdict_by_title():
    judge = FakeJudge({
        "On topic paper": Relevance(relevant=True, confidence=0.95, reason="match"),
        "Off topic paper": Relevance(relevant=False, confidence=0.9, reason="unrelated"),
    })
    v1 = judge.judge("glp-1 cancer", "GLP-1 AND cancer", "On topic paper", "abs")
    v2 = judge.judge("glp-1 cancer", "GLP-1 AND cancer", "Off topic paper", "abs")
    assert v1.relevant is True
    assert v2.relevant is False


def test_fakejudge_default_when_title_unmapped():
    judge = FakeJudge({}, default_relevant=True)
    v = judge.judge("q", None, "Unknown title", None)
    assert v.relevant is True
    assert v.judged_against in ("q", None) or isinstance(v.judged_against, str)


def test_fakejudge_satisfies_protocol():
    assert isinstance(FakeJudge({}), RelevanceJudge)


def test_judge_unreachable_is_exception():
    assert issubclass(JudgeUnreachable, RuntimeError)
