"""Unit tests for the shared, version-agnostic tools module (`backend/tools.py`)."""

from unittest.mock import MagicMock, patch

from backend.tools import (
    build_confirm_and_save_document_tool,
    build_fetch_past_feedback_tool,
    build_save_project_and_tenders_tool,
    build_stub_save_project_and_tenders_tool,
    build_update_open_topics_tool,
    fetch_available_categories,
    reject_document,
)


def test_fetch_available_categories_formats_db_rows():
    """fetch_available_categories returns formatted ID, name, and description rows."""
    mock_rows = [
        {"id": 1, "name": "Plumbing", "description": "Pipe repair"},
        {"id": 2, "name": "Electrical", "description": "Wiring and outlets"},
    ]
    with patch("backend.tools.get_all_categories", return_value=mock_rows):
        result = fetch_available_categories.invoke({})
    assert "ID: 1 | **Plumbing**: Pipe repair" in result
    assert "ID: 2 | **Electrical**: Wiring and outlets" in result


def test_fetch_available_categories_fallback_on_error():
    """fetch_available_categories falls back gracefully when DB raises an error."""
    with patch("backend.tools.get_all_categories", side_effect=RuntimeError("DB down")):
        result = fetch_available_categories.invoke({})
    assert "General Handyman" in result


def test_reject_document_returns_sentinel():
    """reject_document returns REJECTED_DOCUMENT sentinel."""
    result = reject_document.invoke({"reason": "Wrong address"})
    assert result == "REJECTED_DOCUMENT"


def test_update_open_topics_mutates_context():
    """build_update_open_topics_tool updates context['open_topics'] and reports resolution."""
    context = {"open_topics": ["pipe material", "shutoff valve"]}
    tool = build_update_open_topics_tool(context)

    partial = tool.invoke({"remaining_topics": ["shutoff valve"]})
    assert context["open_topics"] == ["shutoff valve"]
    assert "shutoff valve" in partial

    done = tool.invoke({"remaining_topics": []})
    assert context["open_topics"] == []
    assert "All topics resolved" in done


def test_fetch_past_feedback_updates_context_and_caches():
    """build_fetch_past_feedback_tool embeds draft, fetches comments, and guards repeat calls."""
    context = {"has_fetched_past_feedback": False, "open_topics": []}
    mock_embedder = MagicMock()
    mock_embedder.encode.return_value.tolist.return_value = [0.1, 0.2]

    tool = build_fetch_past_feedback_tool(
        context=context,
        identified_categories=[{"category_id": 2, "name": "Plumbing"}],
        embedder=mock_embedder,
    )

    with patch(
        "backend.tools.get_similar_prompts_comments",
        return_value=['[{"comment": "Ask if shutoff valve works"}]'],
    ):
        first = tool.invoke({"draft_markdown": "Fix leaking sink"})

    assert context["has_fetched_past_feedback"] is True
    assert "Ask if shutoff valve works" in first

    second = tool.invoke({"draft_markdown": "Fix leaking sink"})
    assert "Already fetched" in second


def test_confirm_and_save_document_dry_run_skips_db():
    """build_confirm_and_save_document_tool returns mock project ID 9999 in dry_run mode."""
    tool = build_confirm_and_save_document_tool(user_id=4, dry_run=True)
    with patch("backend.tools.create_project") as mock_create:
        result = tool.invoke({"document_markdown": "**Plumbing**\nFix leak"})

    mock_create.assert_not_called()
    assert result.startswith("SAVED_PROJECT_9999_WITH_DOC:")
    assert "**Plumbing**" in result


def test_save_project_and_tenders_dry_run_updates_runtime_data():
    """build_save_project_and_tenders_tool populates runtime_data without writing to DB in dry_run."""
    runtime_data = {
        "project_id": None,
        "identified_categories": [],
        "prompts": [],
        "is_finished": False,
        "decision": None,
    }
    tool = build_save_project_and_tenders_tool(
        user_id=1,
        runtime_data=runtime_data,
        dry_run=True,
    )

    with patch("backend.tools.create_project") as mock_proj, \
         patch("backend.tools.create_project_prompt") as mock_prompt:
        result = tool.invoke({
            "name": "Andrew Galuza",
            "phone": "0506687306",
            "address": "123 Main St",
            "general_description": "Fix kitchen leak",
            "prompts": [{"category_id": 2, "prompt_text": "Repair kitchen sink PVC trap"}],
        })

    mock_proj.assert_not_called()
    mock_prompt.assert_not_called()
    assert "9999" in result
    assert runtime_data["project_id"] == 9999
    assert runtime_data["is_finished"] is True
    assert runtime_data["decision"] == "single"
    assert len(runtime_data["prompts"]) == 1


def test_stub_save_project_and_tenders_tool():
    """Studio stub tool returns deterministic summary without DB access."""
    stub_tool = build_stub_save_project_and_tenders_tool()
    result = stub_tool.invoke({
        "name": "Test User",
        "phone": "0500000000",
        "address": "1 Test Rd",
        "general_description": "Paint wall",
        "prompts": [{"category_id": 3, "prompt_text": "Paint living room wall"}],
    })
    assert "Studio stub" in result
    assert "1 tender(s)" in result


def test_v1_tools_reexports_shared_fetch_available_categories():
    """backend.v1.tools re-exports fetch_available_categories for backward compatibility."""
    from backend.v1.tools import fetch_available_categories as v1_fetch

    assert v1_fetch is fetch_available_categories
