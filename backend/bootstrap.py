import asyncio
import logging
import os
import sys
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

# Add parent directory of 'backend' to python path so internal imports work
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

# --- Internal imports             --- #
import backend.config as app_config
from backend.db import (
    create_client,
    get_all_categories,
    get_all_contractors,
    get_client_by_id,
    get_client_by_phone,
    get_conversation,
    get_conversations_by_client_id,
    get_projects_by_client_id,
    save_conversation,
    update_client,
)
from backend.models import (
    AgentState,
    ChatRequest,
    ChatResponse,
    LoginRequest,
    RegisterRequest,
    UpdateClientRequest,
)
from backend.services.address_hitl import (
    apply_address_confirmation,
    apply_document_approval,
)
from backend.services.jwt_auth import create_jwt_token, extract_client_id_from_jwt

# --- Harness algorithm version    --- #
ALGORITHM_VERSION = os.getenv("ALGORITHM_VERSION", "v2")
if ALGORITHM_VERSION == "v1":
    from backend.v1.engine import Engine
elif ALGORITHM_VERSION == "v2":
    from backend.v2.engine import Engine
else:
    raise ValueError(f"Unknown version: {ALGORITHM_VERSION}")


def load_state_for_session(
    session_id: str,
    client_ip: str = "unknown",
    user_id: Optional[int] = None
) -> AgentState:
    """Load existing session conversation state or create an initialized new state."""
    state_dict = get_conversation(session_id)
    if not state_dict:
        state = AgentState(messages=[], session_id=session_id, ip_address=client_ip)
    else:
        if state_dict.get("CategorizerDecision") == {}:
            state_dict["CategorizerDecision"] = None
        state = AgentState(**state_dict)

    state.ip_address = client_ip
    if user_id is not None:
        state.user_id = user_id

    if state.user_id is not None and not state.client_info:
        client = get_client_by_id(state.user_id)
        if client:
            state.client_info = {
                "name": f"{client.get('name', '')} {client.get('last_name', '')}".strip(),
                "phone": client.get("phone", ""),
                "address": client.get("address", "") or "",
            }

    return state


def format_chat_response(new_state: AgentState, old_msg_count: int) -> ChatResponse:
    """Extract assistant response messages and state metadata into a ChatResponse."""
    new_ai_messages = [
        msg.get("content", "")
        for msg in new_state.messages[old_msg_count:]
        if msg.get("role") == "assistant" and msg.get("content", "").strip() != ""
    ]

    if new_ai_messages:
        reply_text = "\n\n".join(new_ai_messages)
    else:
        reply_text = new_state.messages[-1].get("content", "") if new_state.messages else ""

    return ChatResponse(
        reply=reply_text,
        identified_categories=new_state.identified_categories,
        prompts=new_state.prompts,
        collected_details=new_state.collected_details,
        hitl_request=new_state.hitl_request,
        is_finished=new_state.is_finished,
    )


def _resolve_request_client_id(
    request: Request,
    fallback_user_id: Optional[int] = None,
) -> Optional[int]:
    """Resolve client_id from `Authorization: Bearer <token>` header if provided, else fallback."""
    auth_header = request.headers.get("Authorization", "").strip()
    if not auth_header.lower().startswith("bearer "):
        return fallback_user_id

    bearer_val = auth_header[7:].strip()
    if not bearer_val:
        return fallback_user_id

    test_key = request.headers.get("X-Test-Api-Key")
    expected_key = getattr(app_config, "TEST_API_KEY", None) or os.getenv(
        "TEST_API_KEY", "dev-test-api-key"
    )
    if test_key is not None and test_key == expected_key:
        try:
            return int(bearer_val)
        except ValueError:
            return fallback_user_id

    try:
        return extract_client_id_from_jwt(bearer_val)
    except ValueError:
        return fallback_user_id


def create_app() -> FastAPI:
    """Create the FastAPI app instance with startup wiring and routes.

    This keeps app creation explicit and avoids import-time startup side effects.
    """
    app = FastAPI()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Import version-agnostic testing router mounted with {version} path parameter.
    from backend.routes.testing import router as testing_router
    app.include_router(testing_router, prefix="/api/{version}/tests", tags=["Testing"])

    @app.on_event("startup")
    def startup_event() -> None:
        pass

    # --- REST APIs for Auth --- #
    @app.post("/api/login")
    def login(req: LoginRequest):
        client = get_client_by_phone(req.phone)
        if not client:
            raise HTTPException(status_code=404, detail="Phone number not found")
        token = create_jwt_token(client_id=client["id"])
        return {"message": "Login successful", "client": client, "token": token}

    @app.post("/api/register")
    def register(req: RegisterRequest):
        existing = get_client_by_phone(req.phone)
        if existing:
            raise HTTPException(status_code=400, detail="Phone number already registered")

        client_id = create_client(
            name=req.name,
            last_name=req.last_name,
            phone=req.phone,
            additional_phone=req.additional_phone, # type: ignore
            email=req.email,
            address=req.address,
        )

        if not client_id:
            raise HTTPException(status_code=500, detail="Failed to create user")

        client = get_client_by_phone(req.phone)
        token = create_jwt_token(client_id=client["id"]) if client else ""
        return {"message": "Registration successful", "client": client, "token": token}

    @app.get("/api/client/{client_id}/projects")
    def get_client_projects(client_id: int):
        try:
            return get_projects_by_client_id(client_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/client/{client_id}/conversations")
    def get_client_conversations(client_id: int):
        try:
            return get_conversations_by_client_id(client_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/conversations/{session_id}")
    def get_conversation_endpoint(session_id: str):
        state_json = get_conversation(session_id)
        if not state_json:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return state_json

    @app.put("/api/client/{client_id}")
    def update_client_endpoint(client_id: int, req: UpdateClientRequest):
        success = update_client(
            client_id=client_id,
            name=req.name,
            last_name=req.last_name,
            additional_phone=req.additional_phone, # type: ignore
            email=req.email,
            address=req.address,
        )
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update user")
        return {"message": "Update successful"}

    # --- REST APIs for Categories and Contractors --- #
    @app.get("/api/categories")
    def get_categories():
        try:
            return get_all_categories()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to fetch categories: {str(e)}")

    @app.get("/api/contractors")
    def get_contractors():
        try:
            return get_all_contractors()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to fetch contractors: {str(e)}")

    engine = Engine()

    @app.post("/chat", response_model=ChatResponse)
    async def chat_endpoint(req: ChatRequest, request: Request):
        session_id = req.session_id
        client_ip = request.client.host if request.client else "unknown"
        resolved_user_id = _resolve_request_client_id(request, fallback_user_id=req.user_id)

        # 1. Load session state
        state = load_state_for_session(session_id, client_ip=client_ip, user_id=resolved_user_id)

        if req.selected_address:
            apply_address_confirmation(
                state=state,
                selected_address=req.selected_address,
                is_new_address=req.is_new_address,
                dry_run=False,
            )
        elif req.approved_document:
            apply_document_approval(
                state=state,
                approved_document=req.approved_document,
                dry_run=False,
            )
        else:
            state.hitl_request = None
            msg_data = {"role": "user", "content": req.message}
            if req.image:
                msg_data["image"] = req.image
            state.messages.append(msg_data)
        old_msg_count = len(state.messages)

        # 2. Synchronously snapshot state to JSON before spawning tasks to prevent race conditions
        incoming_state_json = state.model_dump_json()

        # 3. Start LLM call non-blockingly
        llm_task = asyncio.create_task(engine.aprocess(state))

        # 4. Concurrently save incoming user message to DB in worker thread
        db_save_incoming_task = asyncio.create_task(
            asyncio.to_thread(
                save_conversation,
                session_id=session_id,
                client_id=state.user_id or 0,
                state_json=incoming_state_json,
                is_finished=False,
            )
        )

        # 5. Wait for both concurrent operations to complete within REQUEST_TIMEOUT_SECONDS
        timeout_sec = app_config.REQUEST_TIMEOUT_SECONDS
        try:
            new_state, _ = await asyncio.wait_for(
                asyncio.gather(llm_task, db_save_incoming_task),
                timeout=timeout_sec,
            )
        except asyncio.TimeoutError as exc:
            llm_task.cancel()
            db_save_incoming_task.cancel()
            raise HTTPException(
                status_code=504,
                detail=f"Gateway Timeout: Request exceeded {timeout_sec}s timeout.",
            ) from exc

        # 6. Save final state with assistant's reply and any new project/prompts
        await asyncio.to_thread(
            save_conversation,
            session_id=session_id,
            client_id=new_state.user_id or 0,
            state_json=new_state.model_dump_json(),
            is_finished=new_state.is_finished,
        )

        # 7. Format and return response
        return format_chat_response(new_state, old_msg_count)

    return app


app = create_app()
