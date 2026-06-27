import pytest

from living_evidence.agent.interfaces import IntelligenceAgent, NotImplementedAgent


def test_protocol_lists_the_four_steps():
    for name in ("classify", "extract", "propose_facet_label", "judge"):
        assert hasattr(IntelligenceAgent, name)


def test_not_implemented_agent_raises():
    agent = NotImplementedAgent()
    with pytest.raises(NotImplementedError):
        agent.classify("some text")
    with pytest.raises(NotImplementedError):
        agent.extract("text", "PICO", {})
    with pytest.raises(NotImplementedError):
        agent.propose_facet_label("some facet")
    with pytest.raises(NotImplementedError):
        agent.judge("field", "quote")
