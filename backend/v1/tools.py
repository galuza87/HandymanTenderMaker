"""Backward-compatible re-export of shared tools from `backend.tools`."""

from backend.tools import (  # noqa: F401
    PromptInput,
    SaveProjectInput,
    build_confirm_and_save_document_tool,
    build_fetch_past_feedback_tool,
    build_save_project_and_tenders_tool,
    build_stub_save_project_and_tenders_tool,
    build_update_open_topics_tool,
    fetch_available_categories,
    reject_document,
)
