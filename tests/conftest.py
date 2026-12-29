"""Shared by every test."""
import pytest


@pytest.fixture(autouse=True)
def fresh_server_queues(monkeypatch):
    """The program keeps one queue for each model server; no test starts with another's."""
    from living_evidence.agent import model_call
    monkeypatch.setattr(model_call, "_queues", {})
