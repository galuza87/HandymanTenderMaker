"""Unit tests for LangSmith online evaluation session UUID resolution."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.v1.eval.eval_core import resolve_feedback_session_id


VALID_UUID = "01a2c66e-e7ae-73d0-8712-b7c9741fa305"
PROJECT_UUID = "11111111-2222-3333-4444-555555555555"


def test_resolve_feedback_session_id_returns_valid_uuid_directly():
    """A valid UUID string is returned as-is without calling LangSmith read_project."""
    fake_client = MagicMock()
    with patch("backend.v1.eval.eval_core.langsmith_client", fake_client):
        result = resolve_feedback_session_id(VALID_UUID)

    assert result == VALID_UUID
    fake_client.read_project.assert_not_called()


def test_resolve_feedback_session_id_non_uuid_falls_back_to_project_uuid(monkeypatch):
    """Short frontend chat IDs like '8fvzzp' fall back to the LangSmith project UUID."""
    monkeypatch.setenv("LANGSMITH_PROJECT", "HandymanTenderMaker")
    fake_client = MagicMock()
    fake_client.read_project.return_value = SimpleNamespace(id=PROJECT_UUID)

    with patch("backend.v1.eval.eval_core.langsmith_client", fake_client):
        result = resolve_feedback_session_id("8fvzzp")

    assert result == PROJECT_UUID
    fake_client.read_project.assert_called_once_with(project_name="HandymanTenderMaker")


def test_resolve_feedback_session_id_none_without_project_returns_none(monkeypatch):
    """Returns None gracefully when session_id is missing and no project env var is set."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    monkeypatch.delenv("LANGCHAIN_PROJECT", raising=False)

    assert resolve_feedback_session_id(None) is None
