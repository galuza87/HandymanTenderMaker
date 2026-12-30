"""Unit and integration tests for the Address Human-in-the-Loop (HITL) flow."""

from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.models import AgentState, HitlRequest, SavedAddress
from backend.services.address_hitl import (
    apply_address_confirmation,
    build_address_hitl_request,
)
from backend.services.test_evaluator import build_turn_summary


TEST_API_KEY = "dev-test-api-key"
AUTH_HEADERS = {
    "X-Test-Api-Key": TEST_API_KEY,
    "Authorization": "Bearer 1",
}

MOCK_CLIENT = {
    "id": 1,
    "name": "Andrew",
    "last_name": "Galuza",
    "phone": "0506687306",
    "additional_phone": None,
    "email": "galuza87@gmail.com",
    "address": "123 Main St, Tel Aviv",
}

MOCK_ADDRESSES = [
    {"id": 10, "address_text": "123 Main St, Tel Aviv", "is_main": True},
    {"id": 11, "address_text": "45 Herzl St, Haifa", "is_main": False},
]


def test_build_address_hitl_request_lists_main_and_all_saved_addresses():
    """build_address_hitl_request populates main_address and all saved client addresses."""
    with patch(
        "backend.services.address_hitl.get_all_addresses_by_client_id",
        return_value=MOCK_ADDRESSES,
    ):
        req = build_address_hitl_request(
            client_id=1,
            client_info={"address": "123 Main St, Tel Aviv"},
        )

    assert req.type == "address_confirmation"
    assert req.main_address == "123 Main St, Tel Aviv"
    assert len(req.saved_addresses) == 2
    assert req.saved_addresses[0].is_main is True
    assert req.saved_addresses[1].address_text == "45 Herzl St, Haifa"


def test_apply_address_confirmation_existing_address_does_not_insert():
    """Confirming an existing saved address sets address_confirmed without DB insert."""
    state = AgentState(
        user_id=1,
        messages=[{"role": "user", "content": "Fix my sink"}],
        client_info={"name": "Andrew", "phone": "0506687306", "address": "123 Main St, Tel Aviv"},
        hitl_request=HitlRequest(
            type="address_confirmation",
            main_address="123 Main St, Tel Aviv",
            saved_addresses=[SavedAddress(**a) for a in MOCK_ADDRESSES],
        ),
    )

    with patch("backend.services.address_hitl.add_client_address") as mock_add:
        apply_address_confirmation(
            state=state,
            selected_address="45 Herzl St, Haifa",
            is_new_address=False,
            dry_run=False,
        )

    mock_add.assert_not_called()
    assert state.address_confirmed is True
    assert state.hitl_request is None
    assert state.client_info["address"] == "45 Herzl St, Haifa"
    assert any("45 Herzl St, Haifa" in m.get("content", "") for m in state.messages)


def test_apply_address_confirmation_new_address_persists_secondary():
    """Selecting 'Other' with a new address persists it as secondary (is_main=False)."""
    state = AgentState(
        user_id=1,
        messages=[{"role": "user", "content": "Fix my sink"}],
        client_info={"name": "Andrew", "phone": "0506687306", "address": "123 Main St, Tel Aviv"},
    )

    with patch("backend.services.address_hitl.add_client_address", return_value=12) as mock_add:
        apply_address_confirmation(
            state=state,
            selected_address="99 Rothschild Blvd, Tel Aviv",
            is_new_address=True,
            dry_run=False,
        )

    mock_add.assert_called_once_with(1, "99 Rothschild Blvd, Tel Aviv", is_main=False)
    assert state.address_confirmed is True
    assert state.client_info["address"] == "99 Rothschild Blvd, Tel Aviv"


def test_apply_address_confirmation_new_address_dry_run_skips_db():
    """In dry_run mode, a new address updates state without writing to dbo.Addresses."""
    state = AgentState(
        user_id=1,
        messages=[{"role": "user", "content": "Fix my sink"}],
        client_info={"address": "123 Main St, Tel Aviv"},
    )

    with patch("backend.services.address_hitl.add_client_address") as mock_add:
        apply_address_confirmation(
            state=state,
            selected_address="77 Allenby St, Tel Aviv",
            is_new_address=True,
            dry_run=True,
        )

    mock_add.assert_not_called()
    assert state.address_confirmed is True
    assert state.client_info["address"] == "77 Allenby St, Tel Aviv"


def test_evaluator_classifies_structured_hitl_request_as_request_hitl():
    """Any turn returning hitl_request is classified as step='request_hitl' version-agnostically."""
    before = AgentState(messages=[{"role": "user", "content": "Fix my sink"}])
    after = AgentState(
        messages=[
            {"role": "user", "content": "Fix my sink"},
            {"role": "assistant", "content": "Is 123 Main St, Tel Aviv the correct address?"},
        ],
        hitl_request=HitlRequest(
            type="address_confirmation",
            main_address="123 Main St, Tel Aviv",
            saved_addresses=[SavedAddress(**a) for a in MOCK_ADDRESSES],
        ),
    )

    summary = build_turn_summary(before, after)
    assert summary.detected_outcome_type == "request_hitl"


def test_v1_intake_node_pauses_for_address_confirmation_before_draft():
    """v1 intake_node pauses with address_confirmation hitl_request before showing final draft."""
    from backend.v1.agents.intake_coordinator import intake_node

    graph_state = {
        "messages": [{"role": "user", "content": "Fix my kitchen sink PVC trap"}],
        "user_id": 1,
        "client_info": {"name": "Andrew Galuza", "phone": "0506687306", "address": "123 Main St, Tel Aviv"},
        "identified_categories": [{"category_id": 1, "name": "Plumbing"}],
        "has_fetched_past_feedback": True,
        "open_topics": [],
        "address_confirmed": False,
        "dry_run": True,
    }

    with patch(
        "backend.services.address_hitl.get_all_addresses_by_client_id",
        return_value=MOCK_ADDRESSES,
    ):
        result = intake_node(graph_state)

    assert result["next_agent"] == "IntakeCoordinator"
    assert result["hitl_request"]["type"] == "address_confirmation"
    assert result["hitl_request"]["main_address"] == "123 Main St, Tel Aviv"
    assert len(result["hitl_request"]["saved_addresses"]) == 2


def test_process_state_endpoint_surfaces_and_confirms_address_hitl():
    """POST /api/v1/tests/process-state surfaces hitl_request and accepts selected_address."""
    class AddressHitlFakeEngine:
        async def aprocess(self, state: AgentState, dry_run: bool = False) -> AgentState:
            if not state.address_confirmed:
                state.hitl_request = HitlRequest(
                    type="address_confirmation",
                    main_address="123 Main St, Tel Aviv",
                    saved_addresses=[SavedAddress(**a) for a in MOCK_ADDRESSES],
                )
                state.messages.append({
                    "role": "assistant",
                    "content": "Is 123 Main St, Tel Aviv the correct address for this project?",
                })
                return state

            state.hitl_request = None
            state.messages.append({
                "role": "assistant",
                "content": f"**Plumbing**\n\n**Description:**\nFix leak\n\n**Address:**\n{state.client_info['address']}\n\n---\nPlease confirm.",
            })
            return state

    with TestClient(app) as client, \
         patch("backend.routes.testing.get_client_by_id", return_value=MOCK_CLIENT), \
         patch("backend.routes.testing.load_engine", return_value=AddressHitlFakeEngine()):
        # Turn 1: Engine pauses with structured address_confirmation HITL
        resp1 = client.post(
            "/api/v1/tests/process-state",
            json={
                "messages": [{"role": "user", "content": "Fix my kitchen sink"}],
                "expected_step": "request_hitl",
            },
            headers=AUTH_HEADERS,
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert data1["step"] == "request_hitl"
        assert data1["is_step_correct"] is True
        assert data1["hitl_request"]["type"] == "address_confirmation"
        assert data1["hitl_request"]["main_address"] == "123 Main St, Tel Aviv"
        assert len(data1["hitl_request"]["saved_addresses"]) == 2

        # Turn 2: User selects secondary address via structured fields
        resp2 = client.post(
            "/api/v1/tests/process-state",
            json={
                "messages": data1["messages"],
                "selected_address": "45 Herzl St, Haifa",
                "is_new_address": False,
            },
            headers=AUTH_HEADERS,
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["state"]["address_confirmed"] is True
        assert data2["state"]["client_info"]["address"] == "45 Herzl St, Haifa"
        assert data2["hitl_request"] is None
        assert "45 Herzl St, Haifa" in data2["reply"]
