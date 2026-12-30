"""Shared, version-agnostic LangChain tools usable by all engine versions (v1, v2, etc.).

Contains:
- `fetch_available_categories`: Stateless tool listing all contractor trades/categories.
- `reject_document`: Stateless tool signaling user rejection of a drafted tender.
- `build_fetch_past_feedback_tool`: Factory for retrieving past contractor feedback comments.
- `build_update_open_topics_tool`: Factory for updating unresolved intake topics.
- `build_confirm_and_save_document_tool`: Factory for saving a confirmed tender draft.
- `build_save_project_and_tenders_tool`: Factory for saving a project and multi-trade tenders.
- `build_stub_save_project_and_tenders_tool`: Studio/dry-run stub for `save_project_and_tenders`.
"""

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.tools import StructuredTool, tool
from pydantic import BaseModel, Field

from backend.db import (
    create_project,
    create_project_prompt,
    get_all_categories,
)
from backend.db.prompts_repository import get_similar_prompts_comments

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool Input Schemas
# ---------------------------------------------------------------------------

class PromptInput(BaseModel):
    """Single categorized tender prompt passed to `save_project_and_tenders`."""
    category_id: int = Field(
        description="The numeric ID of the trade/category from fetch_available_categories"
    )
    prompt_text: str = Field(
        description="Detailed, professional job description / tender prompt shown to contractors for this trade"
    )


class SaveProjectInput(BaseModel):
    """Structured input schema for `save_project_and_tenders`."""
    name: str = Field(description="Client's full name")
    phone: str = Field(description="Client's contact phone number")
    address: str = Field(description="Client's project job address")
    general_description: str = Field(
        description="High-level overview summary of the entire project scope"
    )
    prompts: List[PromptInput] = Field(
        description="List of one or more tenders (prompts) categorized by trade"
    )


# ---------------------------------------------------------------------------
# Stateless Shared Tools
# ---------------------------------------------------------------------------

@tool
def fetch_available_categories() -> str:
    """Returns a formatted string of all available contractor categories with their IDs from the database.
    ALWAYS use this tool before assigning category IDs to user requests."""
    try:
        categories = get_all_categories()
        lines = [
            f"- ID: {cat['id']} | **{cat['name']}**: {cat['description']}\n"
            for cat in categories
        ]
        return "".join(lines)
    except Exception as exc:
        logger.error(f"Error fetching categories: {exc}")
        return "- ID: 1 | General Handyman\n"


@tool
def reject_document(reason: str) -> str:
    """Rejects the drafted document and routes the user back to fix the details."""
    return "REJECTED_DOCUMENT"


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------

def _parse_feedback_comments(raw_comments: List[str]) -> List[str]:
    """Parse raw JSON or plain-text contractor feedback strings into a flat list."""
    parsed: List[str] = []
    for raw in raw_comments:
        try:
            decoded = json.loads(raw)
        except Exception:
            parsed.append(raw)
            continue

        if isinstance(decoded, list):
            for item in decoded:
                if isinstance(item, dict) and "comment" in item:
                    parsed.append(str(item["comment"]))
        else:
            parsed.append(raw)
    return parsed


def _process_prompts_list(
    project_id: int,
    prompts: List[Dict[str, Any]],
    dry_run: bool,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Format and optionally persist tender prompts for a created project."""
    formatted_prompts: List[Dict[str, Any]] = []
    categories_found: List[Dict[str, Any]] = []
    if not isinstance(prompts, list):
        return formatted_prompts, categories_found

    for idx, prompt_item in enumerate(prompts, start=1):
        p_dict = (
            prompt_item
            if isinstance(prompt_item, dict)
            else (
                prompt_item.model_dump()
                if hasattr(prompt_item, "model_dump")
                else dict(prompt_item)
            )
        )
        cat_id = p_dict.get("category_id", 1)
        prompt_text = p_dict.get("prompt_text", "")

        if not dry_run:
            create_project_prompt(
                project_id=project_id,
                category_id=cat_id,
                prompt_text=prompt_text,
            )

        formatted_prompts.append({
            "id": idx,
            "category_id": cat_id,
            "prompt_text": prompt_text,
        })
        categories_found.append({
            "category_id": cat_id,
            "name": prompt_text[:30] + "...",
        })
    return formatted_prompts, categories_found


# ---------------------------------------------------------------------------
# Stateful Shared Tool Factories
# ---------------------------------------------------------------------------

def build_fetch_past_feedback_tool(
    context: Dict[str, Any],
    identified_categories: Optional[List[Dict[str, Any]]] = None,
    embedder: Any = None,
) -> StructuredTool:
    """Create a `fetch_past_feedback` tool bound to the given mutable turn context."""
    categories = identified_categories or []

    def _fetch_past_feedback(draft_markdown: str) -> str:
        """Embed the draft document and search past tenders for relevant contractor feedback."""
        if context.get("has_fetched_past_feedback"):
            return f"Already fetched. The current open topics are: {context.get('open_topics', [])}"

        try:
            if not embedder:
                return "Embedder not loaded yet."

            embedding = embedder.encode(draft_markdown).tolist()
            cat_id = categories[0].get("category_id", 1) if categories else 1
            raw_comments = get_similar_prompts_comments(cat_id, embedding, limit=5)
            context["has_fetched_past_feedback"] = True

            parsed_comments = _parse_feedback_comments(raw_comments or [])
            if not parsed_comments:
                return "No relevant past feedback found."

            return (
                "PAST FEEDBACK FROM SIMILAR PROJECTS: " + " | ".join(parsed_comments) + "\n\n"
                "INSTRUCTION: Review these comments. Check if they are relevant to this specific project, "
                "AND check if the user has ALREADY provided this information (for example, if the user already gave a model number, "
                "do NOT add 'model number' to open topics and do NOT ask to confirm it). "
                "If there is any relevant information still missing, you MUST call `update_open_topics` "
                "to add those specific topics to the open topics list. If all are irrelevant or already answered, "
                "you MUST still call `update_open_topics` with an empty list to confirm."
            )
        except Exception as exc:
            return f"Error fetching feedback: {exc}"

    return StructuredTool.from_function(
        func=_fetch_past_feedback,
        name="fetch_past_feedback",
        description="Generates an embedding for the drafted job description and checks for past contractor feedback.",
    )


def build_update_open_topics_tool(context: Dict[str, Any]) -> StructuredTool:
    """Create an `update_open_topics` tool bound to the given mutable turn context."""

    def _update_open_topics(remaining_topics: List[str]) -> str:
        """Update the list of unresolved open topics after user answers or feedback review."""
        context["open_topics"] = remaining_topics
        if not remaining_topics:
            return "All topics resolved. You may now present the final draft for confirmation."
        return f"Updated open topics. Remaining: {remaining_topics}"

    return StructuredTool.from_function(
        func=_update_open_topics,
        name="update_open_topics",
        description="Call this tool to update the list of open topics after the user answers a question.",
    )


def build_confirm_and_save_document_tool(
    user_id: int = 1,
    dry_run: bool = False,
) -> StructuredTool:
    """Create a `confirm_and_save_document` tool bound to `user_id` and `dry_run`."""

    def _confirm_and_save_document(document_markdown: str) -> str:
        """Save the confirmed document text after explicit user confirmation."""
        try:
            if dry_run:
                project_id = 9999
            else:
                project_id = create_project(
                    client_id=user_id,
                    description="Drafting structured document...",
                    comments="",
                )
            return f"SAVED_PROJECT_{project_id}_WITH_DOC:\n{document_markdown}"
        except Exception as exc:
            return f"Failed to save to database: {exc}"

    return StructuredTool.from_function(
        func=_confirm_and_save_document,
        name="confirm_and_save_document",
        description="Saves the final document AFTER the user explicitly confirms it.",
    )


def build_save_project_and_tenders_tool(
    user_id: int,
    runtime_data: Dict[str, Any],
    dry_run: bool = False,
) -> StructuredTool:
    """Create a `save_project_and_tenders` tool bound to `user_id`, `runtime_data`, and `dry_run`."""

    def _save_project_and_tenders(
        name: str,
        phone: str,
        address: str,
        general_description: str,
        prompts: List[Dict[str, Any]],
    ) -> str:
        """Persist the client project and categorized tender prompts (or stub in dry_run)."""
        try:
            comments = f"Name: {name}, Phone: {phone}, Address: {address}"
            if dry_run:
                project_id = 9999
            else:
                project_id = create_project(
                    client_id=user_id,
                    description=general_description,
                    comments=comments,
                )
            runtime_data["project_id"] = project_id

            formatted_prompts, categories_found = _process_prompts_list(
                project_id, prompts, dry_run
            )
            runtime_data["prompts"] = formatted_prompts
            runtime_data["identified_categories"] = categories_found
            runtime_data["is_finished"] = True

            if len(formatted_prompts) == 1:
                runtime_data["decision"] = "single"
            elif len(formatted_prompts) > 1:
                runtime_data["decision"] = "multiple"

            return (
                f"Success: Project created with ID {project_id} "
                f"and {len(formatted_prompts)} tenders generated."
            )
        except Exception as exc:
            logger.error(f"Error in save_project_and_tenders: {exc}")
            return f"Error saving project: {exc}"

    return StructuredTool.from_function(
        func=_save_project_and_tenders,
        name="save_project_and_tenders",
        description="Saves the verified client details, project information, and categorized tenders (prompts) into the database.",
        args_schema=SaveProjectInput,
    )


def build_stub_save_project_and_tenders_tool() -> StructuredTool:
    """Create a Studio-safe stub `save_project_and_tenders` tool that performs no DB writes."""

    def _stub_save_project_and_tenders(
        name: str,
        phone: str,
        address: str,
        general_description: str,
        prompts: List[Dict[str, Any]],
    ) -> str:
        """Return a mock confirmation string for LangGraph Studio inspection."""
        return f"[Studio stub] Would save project for {name} with {len(prompts)} tender(s)."

    return StructuredTool.from_function(
        func=_stub_save_project_and_tenders,
        name="save_project_and_tenders",
        description="Saves the verified client details, project information, and categorized tenders (prompts) into the database.",
        args_schema=SaveProjectInput,
    )
