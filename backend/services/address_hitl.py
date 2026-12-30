"""Version-agnostic Address Human-in-the-Loop (HITL) helpers.

Shared across v1, v2, /chat, and /api/{version}/tests/* to build structured
address confirmation prompts and deterministically apply user selections.
"""

import re
from typing import Dict, List, Optional

from backend.db.clients_repository import (
    add_client_address,
    get_all_addresses_by_client_id,
)
from backend.db.projects_repository import create_project
from backend.models import AgentState, HitlRequest, SavedAddress


def build_address_hitl_request(
    client_id: Optional[int],
    client_info: Optional[Dict[str, str]] = None,
) -> HitlRequest:
    """Build a structured address_confirmation HitlRequest with main and saved addresses."""
    info = client_info or {}
    fallback_main = (info.get("address") or "").strip()

    raw_addresses: List[dict] = (
        get_all_addresses_by_client_id(client_id) if client_id is not None else []
    )
    saved_addresses = [
        SavedAddress(
            id=int(addr["id"]),
            address_text=str(addr["address_text"]).strip(),
            is_main=bool(addr.get("is_main", False)),
        )
        for addr in raw_addresses
        if addr.get("address_text")
    ]

    main_address = fallback_main
    if saved_addresses:
        main_entry = next((a for a in saved_addresses if a.is_main), saved_addresses[0])
        main_address = main_entry.address_text
    elif fallback_main:
        saved_addresses = [
            SavedAddress(id=0, address_text=fallback_main, is_main=True)
        ]

    prompt = (
        f"Before I prepare your final project draft, is **{main_address}** "
        "the correct address for this project?"
        if main_address
        else "Before I prepare your final project draft, please enter the address for this project."
    )

    return HitlRequest(
        type="address_confirmation",
        main_address=main_address,
        saved_addresses=saved_addresses,
        prompt=prompt,
    )


def apply_address_confirmation(
    state: AgentState,
    selected_address: str,
    is_new_address: bool = False,
    dry_run: bool = False,
) -> None:
    """Persist a new secondary address if requested, update state, and append confirmation message."""
    cleaned_address = (selected_address or "").strip()
    if not cleaned_address:
        return

    if is_new_address and not dry_run and state.user_id is not None:
        add_client_address(state.user_id, cleaned_address, is_main=False)

    updated_info = dict(state.client_info or {})
    updated_info["address"] = cleaned_address
    state.client_info = updated_info
    state.address_confirmed = True
    state.hitl_request = None
    state.messages.append({
        "role": "user",
        "content": f"Confirmed project address: {cleaned_address}",
    })


def _strip_confirmation_footer(draft_text: str) -> str:
    """Remove trailing divider and confirmation prompt lines from an editable draft."""
    text = (draft_text or "").strip()
    if "---" in text:
        before_divider, after_divider = text.rsplit("---", 1)
        if any(word in after_divider.lower() for word in ("confirm", "correct", "look good", "looks good")):
            text = before_divider.strip()

    lines = text.splitlines()
    while lines and re.search(
        r"(does this look correct|please confirm|looks good|confirm if this)",
        lines[-1],
        re.IGNORECASE,
    ):
        lines.pop()
    return "\n".join(lines).strip()


def build_document_hitl_request(draft_text: str) -> HitlRequest:
    """Build a structured document_confirmation HitlRequest with editable draft_text."""
    cleaned_draft = _strip_confirmation_footer(draft_text)
    return HitlRequest(
        type="document_confirmation",
        draft_text=cleaned_draft,
        prompt="Click Correct to approve, Edit to modify the text directly, or type in the chat below to ask the assistant for changes.",
    )


def apply_document_approval(
    state: AgentState,
    approved_document: str,
    dry_run: bool = False,
) -> None:
    """Persist the project record (unless dry_run), lock confirmed_job_description, and route to TenderCreator."""
    cleaned_doc = (approved_document or "").strip()
    if not cleaned_doc:
        return

    if state.project_id is None:
        if dry_run:
            state.project_id = 9999
        else:
            client_id = state.user_id or 1
            state.project_id = create_project(
                client_id=client_id,
                description="Drafting structured document...",
                comments="",
            )

    state.confirmed_job_description = cleaned_doc
    state.address_confirmed = True
    state.hitl_request = None
    state.next_step = "TenderCreator"
    state.messages.append({
        "role": "user",
        "content": "Approved final project document.",
    })
