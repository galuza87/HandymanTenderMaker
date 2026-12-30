"""Unit and integration tests for the Document Confirmation Human-in-the-Loop (HITL) flow."""

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from backend.main import app
from backend.models import AgentState, HitlRequest
from backend.services.address_hitl import (
    apply_document_approval,
    build_document_hitl_request,
)
from backend.services.test_evaluator import build_turn_summary


AUTH_HEADERS = {
    "X-Test-Api-Key": "dev-test-api-key",
    "Authorization": "Bearer 1",
}

MOCK_CLIENT = {
    "id": 1,
    "name": "Andrew",
    "last_name": "Galuza",
    "phone": "0506687306",
    "additional_phone": None,
    "email": "galuza87@gmail.com",
    "address": "Knnan 16 app38 OrYehuda Israel",
}

SAMPLE_DRAFT = (
    "**Appliance Fixing**\n\n"
    "**Description:**\n"
    "Samsung refrigerator (Model: RF59C701EB1) complete failure.\n\n"
    "**Address:**\n"
    "Knnan 16 app38 OrYehuda Israel\n\n"
    "---\n\n"
    "Does this look correct?"
)


def test_build_document_hitl_request_strips_trailing_confirmation_question():
    """build_document_hitl_request sets type='document_confirmation' and cleans draft_text."""
    req = build_document_hitl_request(SAMPLE_DRAFT)

    assert req.type == "document_confirmation"
    assert req.draft_text is not None
    assert "Samsung refrigerator" in req.draft_text
    assert "Does this look correct?" not in req.draft_text


def test_apply_document_approval_dry_run_skips_db_and_routes_to_tender_creator():
    """Approving or editing a draft sets confirmed_job_description and routes to TenderCreator."""
    state = AgentState(
        user_id=1,
        messages=[{"role": "assistant", "content": SAMPLE_DRAFT}],
        address_confirmed=True,
        hitl_request=HitlRequest(type="document_confirmation", draft_text=SAMPLE_DRAFT),
    )
    edited_doc = "**Appliance Fixing**\n\n**Description:**\nEdited refrigerator description."

    with patch("backend.services.address_hitl.create_project") as mock_create:
        apply_document_approval(state=state, approved_document=edited_doc, dry_run=True)

    mock_create.assert_not_called()
    assert state.project_id == 9999
    assert state.confirmed_job_description == edited_doc
    assert state.next_step == "TenderCreator"
    assert state.hitl_request is None


def test_apply_document_approval_live_creates_project_in_db():
    """In non-dry-run mode, approving a document creates the project record in dbo.Projects."""
    state = AgentState(
        user_id=1,
        messages=[{"role": "assistant", "content": SAMPLE_DRAFT}],
        address_confirmed=True,
    )

    with patch("backend.services.address_hitl.create_project", return_value=42) as mock_create:
        apply_document_approval(state=state, approved_document=SAMPLE_DRAFT, dry_run=False)

    mock_create.assert_called_once()
    assert state.project_id == 42
    assert state.confirmed_job_description == SAMPLE_DRAFT.strip()
    assert state.next_step == "TenderCreator"


def test_evaluator_classifies_document_confirmation_hitl_as_request_hitl():
    """A turn returning HitlRequest(type='document_confirmation') classifies as 'request_hitl'."""
    before = AgentState(messages=[{"role": "user", "content": "Confirmed project address: Knnan 16"}])
    after = AgentState(
        messages=[
            {"role": "user", "content": "Confirmed project address: Knnan 16"},
            {"role": "assistant", "content": SAMPLE_DRAFT},
        ],
        address_confirmed=True,
        hitl_request=build_document_hitl_request(SAMPLE_DRAFT),
    )

    summary = build_turn_summary(before, after)
    assert summary.detected_outcome_type == "request_hitl"


def test_v1_intake_node_emits_document_confirmation_hitl_after_address_confirmed():
    """When address_confirmed=True and LLM outputs the draft, v1 intake_node attaches document_confirmation HITL."""
    from backend.v1.agents.intake_coordinator import intake_node

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {
        "messages": [
            {"role": "user", "content": "Confirmed project address: Knnan 16 app38 OrYehuda Israel"},
            AIMessage(content=SAMPLE_DRAFT),
        ]
    }

    graph_state = {
        "messages": [{"role": "user", "content": "Confirmed project address: Knnan 16 app38 OrYehuda Israel"}],
        "user_id": 1,
        "client_info": {"name": "Andrew Galuza", "phone": "0506687306", "address": "Knnan 16 app38 OrYehuda Israel"},
        "identified_categories": [{"category_id": 1, "name": "Appliance Fixing"}],
        "has_fetched_past_feedback": True,
        "open_topics": [],
        "address_confirmed": True,
        "dry_run": True,
    }

    with patch("backend.v1.agents.intake_coordinator.get_llm", return_value=MagicMock()), \
         patch("backend.v1.agents.intake_coordinator.create_agent", return_value=fake_agent):
        result = intake_node(graph_state)

    assert result["next_agent"] == "IntakeCoordinator"
    assert result["hitl_request"]["type"] == "document_confirmation"
    assert "Samsung refrigerator" in result["hitl_request"]["draft_text"]


def test_v1_intake_node_does_not_emit_document_hitl_on_clarifying_question():
    """If the LLM outputs a clarifying question instead of a structured draft, do not emit document_confirmation HITL."""
    from backend.v1.agents.intake_coordinator import intake_node

    captured_prompt = {}

    def _fake_create_agent(model, tools, prompt):
        captured_prompt["text"] = prompt
        agent = MagicMock()
        agent.invoke.return_value = {
            "messages": [
                {"role": "user", "content": "Confirmed project address: Knnan 16"},
                AIMessage(content="Could you please provide the exact model number?"),
            ]
        }
        return agent

    graph_state = {
        "messages": [{"role": "user", "content": "Confirmed project address: Knnan 16"}],
        "user_id": 1,
        "client_info": {"name": "Andrew Galuza", "phone": "0506687306", "address": "Knnan 16"},
        "identified_categories": [{"category_id": 40, "name": "appliance fixing"}],
        "has_fetched_past_feedback": True,
        "open_topics": [],
        "address_confirmed": True,
        "dry_run": True,
    }

    with patch("backend.v1.agents.intake_coordinator.get_llm", return_value=MagicMock()), \
         patch("backend.v1.agents.intake_coordinator.create_agent", side_effect=_fake_create_agent):
        result = intake_node(graph_state)

    assert result["hitl_request"] is None
    assert "model number" in captured_prompt["text"].lower()
    assert "do not ask" in captured_prompt["text"].lower()


def test_process_state_endpoint_accepts_approved_edited_document():
    """POST /api/v1/tests/process-state accepts approved_document and finalizes the tender."""
    class FinalizeFakeEngine:
        async def aprocess(self, state: AgentState, dry_run: bool = False) -> AgentState:
            assert state.confirmed_job_description == "**Appliance Fixing**\nCustom edited text"
            assert state.project_id == 9999
            state.is_finished = True
            state.messages.append({
                "role": "assistant",
                "content": "Tenders have been finalized and saved!",
            })
            return state

    with TestClient(app) as client, \
         patch("backend.routes.testing.get_client_by_id", return_value=MOCK_CLIENT), \
         patch("backend.routes.testing.load_engine", return_value=FinalizeFakeEngine()):
        resp = client.post(
            "/api/v1/tests/process-state",
            json={
                "messages": [{"role": "assistant", "content": SAMPLE_DRAFT}],
                "approved_document": "**Appliance Fixing**\nCustom edited text",
                "expected_step": "generate_document",
            },
            headers=AUTH_HEADERS,
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["step"] == "generate_document"
    assert data["is_step_correct"] is True
    assert data["state"]["is_finished"] is True
    assert data["state"]["confirmed_job_description"] == "**Appliance Fixing**\nCustom edited text"
